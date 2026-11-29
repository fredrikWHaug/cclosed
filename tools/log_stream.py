import asyncio, struct, sys, time
from bleak import BleakClient, BleakScanner

NAME = sys.argv[sys.argv.index("--name") + 1] if "--name" in sys.argv else "headstage"
CHR = "12345678-1234-5678-1234-56789abcdef1"

path, seconds = sys.argv[1], float(sys.argv[2])
fh = open(path, "wb")
n = [0]

def record(data):
    fh.write(struct.pack("<dH", time.time(), len(data)) + bytes(data))
    n[0] += 1

async def main():
    dev = await BleakScanner.find_device_by_name(NAME, timeout=15)
    if dev is None:
        raise SystemExit(f"'{NAME}' not found - is the DK advertising?")
    async with BleakClient(dev) as client:
        await client.start_notify(CHR, lambda _, data: record(data))
        print(f"logging to {path} for {seconds:.0f} s over BLE")
        await asyncio.sleep(seconds)

asyncio.run(main())
fh.close()
print(f"done: {n[0]} packets")
