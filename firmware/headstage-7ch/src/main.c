#include <math.h>
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/conn.h>
#include <nrfx_spim.h>
#include <hal/nrf_spim.h>
#include <hal/nrf_timer.h>
#include <hal/nrf_dppi.h>
#include <hal/nrf_gpio.h>
#include <helpers/nrfx_gppi.h>

#define N_CH 7
#define CH_RATE_HZ 12000u
#define RATE_HZ (N_CH * CH_RATE_HZ)

/* Spike windows: detect on a 300 Hz high-passed signal, send only a short window around each trough */
#define HP_HZ 300.0f
#define THRESH_SIGMA 4.0f
#define SIGMA_PER_MEAN 1.3263f              /* sigma / mean|y| for Gaussian y clipped at 3x the estimate */
#define NOISE_ALPHA (1.0f / 4096.0f)        /* running mean of |y|, ~0.34 s at 12 kS/s */
#define SETTLE (CH_RATE_HZ / 2u)            /* no detections for 0.5 s while the noise estimate warms up */
#define PRE  (CH_RATE_HZ * 2u / 3000u)      /* 0.67 ms before the trough */
#define POST (CH_RATE_HZ * 4u / 3000u)      /* 1.33 ms from the trough on */
#define WIN  (PRE + POST)
#define REFRACT (3u * CH_RATE_HZ / 1000u)   /* 3 ms dead time after a spike */
#define MAX_TRACK (2u * CH_RATE_HZ / 1000u) /* give up following a trough after 2 ms */
#define RING 64
BUILD_ASSERT(WIN + MAX_TRACK < RING, "ring must hold the window plus the trough search");

/* Event, same layout as the window firmware so its Mac scripts read it:
 * seq u16 | ch u8 | n u8 | pre u8 | trough_index u32 | n x 12-bit samples packed two per 3 bytes (16 codes = 3.12 uV per step) */
#define EV_BYTES (9 + (3 * WIN + 1) / 2)
#define EV_PER_NOTIFY (244 / EV_BYTES)
#define EV_QUEUE 64
#define BURST_STEP_NS 2000u             
/* Burst of N_CH frames per sample period, BURST_STEP_NS apart. TIMER00 (6 compare channels) fires frames 0-4 and,
 * half a step after frame 4, starts TIMER21; TIMER21 (6 compare channels, peripheral domain) fires frames 5.. and stops. */
#define T00_FRAMES 5
BUILD_ASSERT(N_CH > T00_FRAMES && N_CH <= T00_FRAMES + 6, "frames 5.. use TIMER21's 6 compare channels");

#define REWIND_AT 0xFFFFFFFFu
#define RX_TOTAL 40960u
#define RESTART_AT (RX_TOTAL - 4096u)

#define PIN_SCK NRF_GPIO_PIN_MAP(2, 1)
#define PIN_MOSI NRF_GPIO_PIN_MAP(2, 2)
#define PIN_MISO NRF_GPIO_PIN_MAP(2, 4)
#define PIN_CSN NRF_GPIO_PIN_MAP(2, 5)

#define CONVERT(ch) ((uint16_t)(((ch) & 0x3F) << 8))
#define READ(r) ((uint16_t)(0xC000 | (((r) & 0x3F) << 8)))
#define WRITE(r, d) ((uint16_t)(0x8000 | (((r) & 0x3F) << 8) | ((d) & 0xFF)))
#define CALIBRATE ((uint16_t)0x5500)

static nrfx_spim_t spim = NRFX_SPIM_INSTANCE(NRF_SPIM00);
static uint8_t drv_tx[2], drv_rx[2];            

static uint16_t rx_region[RX_TOTAL];             

static uint8_t tx_region[2 * RX_TOTAL];

static uint16_t xfer(uint16_t cmd)
{
	drv_tx[0] = (uint8_t)(cmd >> 8);
	drv_tx[1] = (uint8_t)cmd;
	nrfx_spim_xfer_desc_t x = NRFX_SPIM_XFER_TRX(drv_tx, 2, drv_rx, 2);
	nrfx_spim_xfer(&spim, &x, 0);
	return (uint16_t)((drv_rx[0] << 8) | drv_rx[1]);
}

static const uint16_t init_seq[] = {
	WRITE(0, 0xDE), WRITE(1, 32), WRITE(2, 40), WRITE(3, 0x00), WRITE(4, 0x00),
	WRITE(5, 0x00), WRITE(6, 0x00), WRITE(7, 0x00),
	WRITE(8, 17), WRITE(9, 0), WRITE(10, 16), WRITE(11, 0),
	WRITE(12, 5), WRITE(13, 1),
	WRITE(14, 0xFF), WRITE(15, 0xFF), WRITE(16, 0xFF), WRITE(17, 0xFF),
	WRITE(18, 0xFF), WRITE(19, 0xFF), WRITE(20, 0xFF), WRITE(21, 0xFF),
};

static void intan_init(void)
{
	xfer(READ(40)); xfer(READ(41));
	char id[6] = { 0 };
	id[0] = (char)xfer(READ(42));
	id[1] = (char)xfer(READ(43));
	id[2] = (char)xfer(READ(44));
	id[3] = (char)xfer(READ(63));
	id[4] = (char)xfer(READ(63));
	printk("ROM 40-44 = \"%s\" (expect INTAN)\n", id);

	for (int i = 0; i < ARRAY_SIZE(init_seq); i++) {
		xfer(init_seq[i]);
	}
	xfer(CALIBRATE);
	for (int i = 0; i < 9; i++) {
		xfer(READ(63));
	}
	printk("Intan configured (10 Hz - 10 kHz, amps on, calibrated)\n");
}

#define SVC_UUID BT_UUID_128_ENCODE(0x12345678, 0x1234, 0x5678, 0x1234, 0x56789abcdef0)
#define CHR_UUID BT_UUID_128_ENCODE(0x12345678, 0x1234, 0x5678, 0x1234, 0x56789abcdef1)
static struct bt_uuid_128 svc_uuid = BT_UUID_INIT_128(SVC_UUID);
static struct bt_uuid_128 chr_uuid = BT_UUID_INIT_128(CHR_UUID);
static volatile bool notify_enabled;

static void ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
	notify_enabled = (value == BT_GATT_CCC_NOTIFY);
}

BT_GATT_SERVICE_DEFINE(stream_svc,
	BT_GATT_PRIMARY_SERVICE(&svc_uuid),
	BT_GATT_CHARACTERISTIC(&chr_uuid.uuid, BT_GATT_CHRC_NOTIFY, BT_GATT_PERM_NONE, NULL, NULL, NULL),
	BT_GATT_CCC(ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
);

static const struct bt_data ad[] = {
	BT_DATA_BYTES(BT_DATA_FLAGS, (BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR)),
	BT_DATA(BT_DATA_NAME_COMPLETE, CONFIG_BT_DEVICE_NAME,
		sizeof(CONFIG_BT_DEVICE_NAME) - 1),
};

static void connected(struct bt_conn *conn, uint8_t err)
{
	if (!err) {
		static const struct bt_le_conn_param fast_params = BT_LE_CONN_PARAM_INIT(6, 12, 0, 400);
		bt_conn_le_param_update(conn, &fast_params);
		bt_conn_le_phy_update(conn, BT_CONN_LE_PHY_PARAM_2M);
	}
}
static void disconnected(struct bt_conn *conn, uint8_t reason)
{
	notify_enabled = false;
}
static void param_updated(struct bt_conn *conn, uint16_t interval,
			   uint16_t latency, uint16_t timeout)
{
	printk("conn interval now %u.%02u ms\n",
	       (interval * 125u) / 100u, (interval * 125u) % 100u);
}
BT_CONN_CB_DEFINE(conn_cbs) = {
	.connected = connected,
	.disconnected = disconnected,
	.le_param_updated = param_updated,
};

static nrfx_gppi_handle_t frames_conn, t21_conn;   /* event wiring, set up once in burst_wiring_init() */

static inline uint32_t acq_pos(void)
{
	return (NRF_SPIM00->DMA.RX.PTR - (uint32_t)rx_region) / 2u;
}

static void acq_start(void)
{
	xfer(READ(40)); xfer(READ(41));
	char rom[6] = { 0 };
	rom[0] = (char)xfer(READ(42));
	rom[1] = (char)xfer(READ(43));
	rom[2] = (char)xfer(READ(44));
	rom[3] = (char)xfer(READ(63));
	rom[4] = (char)xfer(READ(63));
	if (rom[0] != 'I' || rom[1] != 'N' || rom[2] != 'T') {
		printk("acq_start: ROM check FAILED (\"%s\")\n", rom);
	}

	xfer(CONVERT(0));
	xfer(CONVERT(1 % N_CH));

	for (uint32_t i = 0; i < RX_TOTAL; i++) {
		uint16_t cmd = CONVERT((i + 2u) % N_CH);
		tx_region[2 * i]     = (uint8_t)(cmd >> 8);
		tx_region[2 * i + 1] = (uint8_t)cmd;
	}
	nrf_spim_tx_buffer_set(NRF_SPIM00, tx_region, 2);
	nrf_spim_rx_buffer_set(NRF_SPIM00, (uint8_t *)rx_region, 2);
	nrf_spim_tx_list_enable(NRF_SPIM00);
	nrf_spim_rx_list_enable(NRF_SPIM00);
	nrf_spim_event_clear(NRF_SPIM00, NRF_SPIM_EVENT_END);
	nrf_spim_enable(NRF_SPIM00);

	uint32_t base = NRF_TIMER_BASE_FREQUENCY_GET(NRF_TIMER00);
	uint32_t cc   = base / CH_RATE_HZ;
	uint32_t step = (uint32_t)((uint64_t)base * BURST_STEP_NS / 1000000000u);
	nrf_timer_task_trigger(NRF_TIMER00, NRF_TIMER_TASK_STOP);
	nrf_timer_task_trigger(NRF_TIMER00, NRF_TIMER_TASK_CLEAR);
	nrf_timer_mode_set(NRF_TIMER00, NRF_TIMER_MODE_TIMER);
	nrf_timer_bit_width_set(NRF_TIMER00, NRF_TIMER_BIT_WIDTH_32);
	nrf_timer_prescaler_set(NRF_TIMER00, 0);
	nrf_timer_cc_set(NRF_TIMER00, NRF_TIMER_CC_CHANNEL0, cc);          /* frame 0, and the period (clears the timer) */
	nrf_timer_shorts_enable(NRF_TIMER00, NRF_TIMER_SHORT_COMPARE0_CLEAR_MASK);
	for (uint32_t k = 1; k < T00_FRAMES; k++) {
		nrf_timer_cc_set(NRF_TIMER00, (nrf_timer_cc_channel_t)k, k * step);    /* frames 1-4 */
	}
	nrf_timer_cc_set(NRF_TIMER00, NRF_TIMER_CC_CHANNEL5, (T00_FRAMES - 1) * step + step / 2);   /* starts TIMER21 */

	/* TIMER21 runs once per period, from half a step after frame 4: frame 5+j fires at (j + 0.5) steps, then it stops */
	uint32_t base21 = NRF_TIMER_BASE_FREQUENCY_GET(NRF_TIMER21);
	uint32_t step21 = (uint32_t)((uint64_t)base21 * BURST_STEP_NS / 1000000000u);
	uint32_t last = N_CH - T00_FRAMES - 1;
	nrf_timer_task_trigger(NRF_TIMER21, NRF_TIMER_TASK_STOP);
	nrf_timer_task_trigger(NRF_TIMER21, NRF_TIMER_TASK_CLEAR);
	nrf_timer_mode_set(NRF_TIMER21, NRF_TIMER_MODE_TIMER);
	nrf_timer_bit_width_set(NRF_TIMER21, NRF_TIMER_BIT_WIDTH_32);
	nrf_timer_prescaler_set(NRF_TIMER21, 0);
	for (uint32_t j = 0; j <= last; j++) {
		nrf_timer_cc_set(NRF_TIMER21, (nrf_timer_cc_channel_t)j, step21 / 2 + j * step21);
	}
	nrf_timer_shorts_enable(NRF_TIMER21, nrf_timer_short_compare_stop_get((nrf_timer_cc_channel_t)last) |
					     nrf_timer_short_compare_clear_get((nrf_timer_cc_channel_t)last));

	nrfx_gppi_conn_enable(frames_conn);
	nrfx_gppi_conn_enable(t21_conn);
	nrf_timer_task_trigger(NRF_TIMER00, NRF_TIMER_TASK_START);

	printk("hw-timed burst: %u frames %u ns apart (TIMER00 frames 0-%u, TIMER21 frames %u-%u), %u.%03u kS/s per channel\n",
	       N_CH, BURST_STEP_NS, T00_FRAMES - 1, T00_FRAMES, N_CH - 1, (base / cc) / 1000u, (base / cc) % 1000u);
}

static void acq_stop(void)
{
	nrf_timer_task_trigger(NRF_TIMER00, NRF_TIMER_TASK_STOP);
	nrf_timer_task_trigger(NRF_TIMER21, NRF_TIMER_TASK_STOP);
	nrf_timer_task_trigger(NRF_TIMER21, NRF_TIMER_TASK_CLEAR);
	nrfx_gppi_conn_disable(frames_conn);
	nrfx_gppi_conn_disable(t21_conn);
	k_busy_wait(100);
	nrf_spim_disable(NRF_SPIM00);

	nrf_spim_tx_list_disable(NRF_SPIM00);
	nrf_spim_rx_list_disable(NRF_SPIM00);
	nrf_spim_event_clear(NRF_SPIM00, NRF_SPIM_EVENT_END);
	nrf_spim_enable(NRF_SPIM00);
}

/* Event wiring, set up once: every frame event -> SPIM00 START (TIMER21's events cross from the peripheral domain),
 * and TIMER00 COMPARE5 -> TIMER21 START (crossing the other way). */
static int burst_wiring_init(void)
{
	uint32_t spim_start = nrf_spim_task_address_get(NRF_SPIM00, NRF_SPIM_TASK_START);
	int err = nrfx_gppi_conn_alloc(nrf_timer_event_address_get(NRF_TIMER21, NRF_TIMER_EVENT_COMPARE0),
				       spim_start, &frames_conn);
	for (uint32_t j = 1; !err && j < N_CH - T00_FRAMES; j++) {
		err = nrfx_gppi_ep_attach(nrf_timer_event_address_get(NRF_TIMER21, nrf_timer_compare_event_get(j)), frames_conn);
	}
	for (uint32_t k = 0; !err && k < T00_FRAMES; k++) {
		err = nrfx_gppi_ep_attach(nrf_timer_event_address_get(NRF_TIMER00, nrf_timer_compare_event_get(k)), frames_conn);
	}
	if (!err) {
		err = nrfx_gppi_conn_alloc(nrf_timer_event_address_get(NRF_TIMER00, NRF_TIMER_EVENT_COMPARE5),
					   nrf_timer_task_address_get(NRF_TIMER21, NRF_TIMER_TASK_START), &t21_conn);
	}
	return err;
}

/* ---- per-channel spike detector ---- */
struct chan {
	float x1, y1;               /* high-pass state */
	float noise;                /* running mean of |y| */
	float ring[RING];           /* recent high-passed samples */
	uint32_t n;                 /* this channel's sample counter */
	uint32_t dead_until;        /* no new detection before this sample */
	bool tracking;              /* following a trough below threshold */
	uint32_t start, trough;
	float trough_val;
};
static struct chan chans[N_CH];
static uint8_t evq[EV_QUEUE][EV_BYTES];
static uint32_t evq_w, evq_r;
static uint16_t ev_seq;
static uint32_t detected, dropped;

static int16_t to12(float y)                /* 0.195 uV codes -> 12-bit two's complement, 16 codes per step */
{
	int32_t v = (int32_t)(y >= 0 ? y / 16.0f + 0.5f : y / 16.0f - 0.5f);
	return (int16_t)CLAMP(v, -2048, 2047);
}

static void emit(uint8_t ch, struct chan *c)
{
	detected++;
	if (evq_w - evq_r >= EV_QUEUE) {
		dropped++;                          /* radio is behind; drop rather than stall acquisition */
		return;
	}
	uint8_t *e = evq[evq_w % EV_QUEUE];
	e[0] = (uint8_t)ev_seq; e[1] = (uint8_t)(ev_seq >> 8); ev_seq++;
	e[2] = ch; e[3] = WIN; e[4] = PRE;
	e[5] = (uint8_t)c->trough; e[6] = (uint8_t)(c->trough >> 8);
	e[7] = (uint8_t)(c->trough >> 16); e[8] = (uint8_t)(c->trough >> 24);
	uint8_t *b = e + 9;
	for (uint32_t k = 0; k < WIN; k += 2) {
		uint16_t a = (uint16_t)to12(c->ring[(c->trough - PRE + k) % RING]) & 0xFFF;
		uint16_t v = k + 1 < WIN ? (uint16_t)to12(c->ring[(c->trough - PRE + k + 1) % RING]) & 0xFFF : 0;
		*b++ = (uint8_t)a;
		*b++ = (uint8_t)((a >> 8) | (v << 4));
		*b++ = (uint8_t)(v >> 4);
	}
	evq_w++;
}

static void process(uint8_t ch, int16_t x)
{
	static const float RC = 1.0f / (2.0f * 3.14159265f * HP_HZ);
	static const float DT = 1.0f / CH_RATE_HZ;
	struct chan *c = &chans[ch];
	float y = (RC / (RC + DT)) * (c->y1 + x - c->x1);   /* first-order high-pass */
	c->x1 = x; c->y1 = y;
	c->ring[c->n % RING] = y;

	if (c->tracking) {
		if (c->n - c->start < MAX_TRACK && y < c->trough_val) {   /* follow the trough for at most 2 ms */
			c->trough_val = y; c->trough = c->n;
		}
		if (c->n == c->trough + POST - 1) {                       /* last sample of the window has arrived */
			emit(ch, c);
			c->tracking = false;
			c->dead_until = c->trough + REFRACT;
		}
	} else if (c->n >= c->dead_until) {
		float a = fabsf(y);
		c->noise += (MIN(a, 3.0f * c->noise + 1.0f) - c->noise) * NOISE_ALPHA;
		if (c->n >= SETTLE && y < -THRESH_SIGMA * SIGMA_PER_MEAN * c->noise) {
			c->tracking = true;
			c->start = c->trough = c->n;
			c->trough_val = y;
		}
	}
	c->n++;
}

int main(void)
{
	nrfx_spim_config_t cfg = NRFX_SPIM_DEFAULT_CONFIG(PIN_SCK, PIN_MOSI, PIN_MISO, PIN_CSN);
	cfg.frequency = 16000000u;           
	cfg.mode = NRF_SPIM_MODE_0;
	cfg.bit_order = NRF_SPIM_BIT_ORDER_MSB_FIRST;
	cfg.use_hw_ss = true;
	cfg.ss_duration = 20;                   
	cfg.rx_delay = 6;                    

	if (nrfx_spim_init(&spim, &cfg, NULL, NULL) != 0) {
		printk("spim init failed\n");
		return 0;
	}
	intan_init();
	int werr = burst_wiring_init();
	if (werr) {
		printk("burst wiring failed (%d)\n", werr);
		return 0;
	}

	if (bt_enable(NULL) != 0 ||
	    bt_le_adv_start(BT_LE_ADV_PARAM(BT_LE_ADV_OPT_CONN,
					    BT_GAP_ADV_FAST_INT_MIN_2,
					    BT_GAP_ADV_FAST_INT_MAX_2, NULL),
			    ad, ARRAY_SIZE(ad), NULL, 0) != 0) {
		printk("BLE init failed\n");
		return 0;
	}
	printk("advertising as '%s' - spike windows, %u ch x %u S/s, %u+%u samples, %u sigma, %u B per event\n",
	       CONFIG_BT_DEVICE_NAME, N_CH, CH_RATE_HZ, PRE, POST, (unsigned)THRESH_SIGMA, EV_BYTES);

	while (1) {
		while (!notify_enabled) {
			k_msleep(20);
		}
		printk("subscribed - detecting on %u channels\n", N_CH);
		memset(chans, 0, sizeof(chans));
		for (int ch = 0; ch < N_CH; ch++) {
			chans[ch].noise = 200.0f;           /* ~39 uV starting guess so the estimate settles quickly */
		}
		evq_w = evq_r = 0;
		ev_seq = 0;
		detected = dropped = 0;
		uint32_t r_pos = 0, drained = 0, sent = 0, restarts = 0;
		uint32_t last_drained = 0, last_detected = 0, last_sent = 0, last_dropped = 0;
		int64_t first_queued = 0, next_report = k_uptime_get() + 1000;
		acq_start();

		while (notify_enabled) {
			uint32_t w = acq_pos();
			bool wrap = w >= RESTART_AT;
			if (wrap) {
				acq_stop();                     /* region nearly full: stop, drain the rest, start over */
			} else if (w > 0) {
				w -= 1;                         /* the DMA pointer moves when a frame starts; the newest slot may not be written yet */
			}
			if (w > r_pos) {
				drained += w - r_pos;
			}
			for (; r_pos < w; r_pos++) {
				uint16_t s = rx_region[r_pos];
				s = (uint16_t)((s >> 8) | (s << 8));
				process(r_pos % N_CH, (int16_t)(s - 32768));
			}
			if (wrap) {
				r_pos = 0;
				restarts++;
				acq_start();
				continue;
			}

			/* send full notifications, or whatever is queued once the oldest event has waited 5 ms */
			uint32_t queued = evq_w - evq_r;
			if (queued == 0) {
				first_queued = 0;
			} else if (first_queued == 0) {
				first_queued = k_uptime_get();
			}
			if (queued >= EV_PER_NOTIFY || (queued && k_uptime_get() - first_queued >= 5)) {
				uint32_t n = MIN(queued, (uint32_t)EV_PER_NOTIFY);
				n = MIN(n, EV_QUEUE - (evq_r % EV_QUEUE));      /* contiguous in the queue */
				if (bt_gatt_notify(NULL, &stream_svc.attrs[1], evq[evq_r % EV_QUEUE], n * EV_BYTES) == 0) {
					evq_r += n; sent += n;
					first_queued = 0;
				}
			}
			k_yield();

			if (k_uptime_get() >= next_report) {
				next_report += 1000;
				printk("[headstage] %u S/s drained  ch0 noise %u uV  detected %u/s  sent %u/s  dropped %u/s  queued %u  restarts %u\n",
				       drained - last_drained, (unsigned)(chans[0].noise * SIGMA_PER_MEAN * 0.195f),
				       detected - last_detected, sent - last_sent, dropped - last_dropped, evq_w - evq_r, restarts);
				last_drained = drained; last_detected = detected; last_sent = sent; last_dropped = dropped;
			}
		}
		acq_stop();
		printk("unsubscribed\n");
	}
	return 0;
}
