#!/usr/bin/env python3
"""
Flash Qualcomm 9008 (EDL) device from macOS via IOUSBHost proxy.
Usage: sudo python3 flash.py
"""
import subprocess, struct, sys, time, os, glob, xml.etree.ElementTree as ET

PROXY = "/tmp/usb_host_proxy"
ROM = "/tmp/miui_extract/umi_images_V14.0.3.0.TJBCNXM_13.0"
IMAGES = os.path.join(ROM, "images")

def compile_proxy():
    if os.path.exists(PROXY) and os.path.getmtime(PROXY) > os.path.getmtime(PROXY + ".m"):
        return
    print("Compiling USB proxy...", flush=True)
    r = subprocess.run([
        "clang", "-o", PROXY, PROXY + ".m",
        "-framework", "Foundation", "-framework", "IOKit",
        "-framework", "IOUSBHost", "-fobjc-arc"
    ], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"Compile error:\n{r.stderr}", file=sys.stderr)
        sys.exit(1)

class USBProxy:
    def __init__(self):
        self.proc = subprocess.Popen(
            ["sudo", PROXY],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0
        )
    
    def wait_ready(self, timeout=15):
        for line in self.proc.stderr:
            l = line.decode(errors='replace').strip()
            if l: print(f"  [proxy] {l}", flush=True)
            if 'Pipes ready' in l or 'OK' in l:
                # Read the OK from stdout
                tag = self.proc.stdout.read(2)
                if tag == b'OK': return True
                return False
            if 'No device' in l or 'error' in l.lower(): return False
        return False
    
    def write(self, data):
        self.proc.stdin.write(b'W')
        self.proc.stdin.write(struct.pack('<I', len(data)))
        self.proc.stdin.write(data)
        self.proc.stdin.flush()
        r = self.proc.stdout.read(2)
        if r == b'OK': return True
        if r == b'ER':
            self.proc.stdout.read(4)
            raise Exception("USB write error")
        raise Exception(f"Unexpected: {r}")
    
    def read(self, timeout_ms=30000):
        self.proc.stdin.write(b'R')
        self.proc.stdin.write(struct.pack('<I', timeout_ms))
        self.proc.stdin.flush()
        tag = self.proc.stdout.read(1)
        if tag == b'D':
            hdr = self.proc.stdout.read(4)
            n = struct.unpack('<I', hdr)[0]
            d = b''
            while len(d) < n:
                c = self.proc.stdout.read(n - len(d))
                if not c: raise Exception("interrupted")
                d += c
            return d
        elif tag == b'E':
            self.proc.stdout.read(4)
            raise Exception("USB read error")
        raise Exception(f"Unexpected tag: {tag}")
    
    def close(self):
        try:
            self.proc.stdin.write(b'Q')
            self.proc.stdin.flush()
        except: pass
        self.proc.wait(timeout=5)

def do_sahara(usb):
    """Complete Sahara protocol to load firehose programmer."""
    print("\n=== SAHARA ===", flush=True)
    
    # Read HELLO
    pkt = usb.read(15000)
    cmd = struct.unpack('<I', pkt[0:4])[0]
    if cmd != 0x01:
        print(f"  Expected HELLO (0x01), got 0x{cmd:02x}")
        return False
    
    ver = struct.unpack('<I', pkt[8:12])[0]
    mode = struct.unpack('<I', pkt[20:24])[0]
    print(f"  HELLO: v{ver} mode={mode}", flush=True)
    
    # Send HELLO_RESP
    resp = struct.pack('<IIIIIIIIIIII', 0x02, 0x30, ver, 1, 0, mode, 1, 2, 3, 4, 5, 6)
    usb.write(resp)
    
    # Upload firehose programmer
    elf_path = os.path.join(IMAGES, "prog_ufs_firehose_sm8250_ddr_5.elf")
    if not os.path.exists(elf_path):
        print(f"  Firehose programmer not found: {elf_path}")
        return False
    
    with open(elf_path, 'rb') as f:
        loader = f.read()
    print(f"  Loader: {len(loader)} bytes", flush=True)
    
    loader_sent = False
    attempts = 0
    while attempts < 200:
        pkt = usb.read(30000)
        cmd = struct.unpack('<I', pkt[0:4])[0]
        
        if cmd == 0x03:  # READ_DATA
            offset = struct.unpack('<I', pkt[4:8])[0]
            length = struct.unpack('<I', pkt[8:12])[0]
            usb.write(loader[offset:offset+length])
            if not loader_sent:
                print(f"  Uploading loader...", end='', flush=True)
                loader_sent = True
        elif cmd == 0x04:  # END_TRANSFER
            print(f"\n  END_TRANSFER", flush=True)
            usb.write(struct.pack('<II', 0x05, 8))
            break
        elif cmd == 0x0B:  # EXECUTE
            print(f"\n  EXECUTE", flush=True)
            usb.write(struct.pack('<II', 0x0C, 8))
        elif cmd == 0x12:  # 64BIT_MEMORY_READ_DATA
            # Handle 64-bit variant
            offset = struct.unpack('<Q', pkt[4:12])[0]
            length = struct.unpack('<Q', pkt[12:20])[0]
            usb.write(loader[offset:offset+length])
        else:
            print(f"\n  Unknown cmd 0x{cmd:02x}", flush=True)
            attempts += 1
            continue
        attempts += 1
    
    print("  Sahara complete", flush=True)
    return True

def do_firehose(usb):
    """Send Firehose XML commands."""
    print("\n=== FIREHOSE ===", flush=True)
    time.sleep(0.5)
    
    def send_xml(xml_str):
        data = xml_str.encode('utf-8')
        usb.write(data)
        resp = usb.read(10000)
        try:
            text = resp.decode('utf-8', errors='replace').strip()
            return text
        except:
            return resp.hex()
    
    # NOP
    resp = send_xml('<?xml version="1.0" ?><data><nop /></data>')
    print(f"  NOP: {resp[:80]}", flush=True)
    
    # Configure
    resp = send_xml('<?xml version="1.0" ?><data><configure MemoryReadBufferSize="1048576" MaxPayloadSizeToTarget="1048576" ZlpAwareHost="1" SkipStorageInit="0" /></data>')
    print(f"  Configure: {resp[:80]}", flush=True)
    
    # Read partition table
    resp = send_xml('<?xml version="1.0" ?><data><read_sector_address SECTOR_SIZE_IN_BYTES="512" num_partition_sectors="33" physical_address_in_bytes="0" /></data>')
    print(f"  Read GPT: {resp[:80]}", flush=True)
    
    return True

def flash_partitions(usb, partitions):
    """Flash all partition images."""
    print(f"\n=== FLASHING {len(partitions)} PARTITIONS ===", flush=True)
    ok = 0
    fail = 0
    for i, (name, path, addr, size) in enumerate(partitions):
        print(f"  [{i+1}/{len(partitions)}] {name} ", end='', flush=True)
        if not os.path.exists(path):
            print("SKIP (no file)")
            continue
        
        with open(path, 'rb') as f:
            data = f.read()
        
        xml = f'<?xml version="1.0" ?><data><program SECTOR_SIZE_IN_BYTES="512" num_partition_sectors="{(len(data)+511)//512}" physical_address_in_bytes="{addr}" filename="NAND" /></data>'
        try:
            usb.write(xml.encode('utf-8'))
            resp = usb.read(30000)
            text = resp.decode('utf-8', errors='replace')[:50]
            if 'value="ACK"' in text:
                # Send data
                usb.write(data)
                resp2 = usb.read(60000)
                text2 = resp2.decode('utf-8', errors='replace')[:50]
                print(f"OK ({len(data)} bytes)")
                ok += 1
            else:
                print(f"ERR: {text}")
                fail += 1
        except Exception as e:
            print(f"FAIL: {e}")
            fail += 1
    
    print(f"\n=== DONE: OK={ok} FAIL={fail} ===")
    return ok, fail

def main():
    compile_proxy()
    
    print("Connecting to device...", flush=True)
    usb = USBProxy()
    if not usb.wait_ready():
        print("Failed to connect", file=sys.stderr)
        usb.close()
        sys.exit(1)
    
    print("Connected!\n", flush=True)
    
    try:
        if not do_sahara(usb):
            print("Sahara failed", file=sys.stderr)
            return
        
        if not do_firehose(usb):
            print("Firehose init failed", file=sys.stderr)
            return
        
        # Parse rawprogram XML for partition layout
        partitions = []
        for xmlf in sorted(glob.glob(os.path.join(IMAGES, "rawprogram*.xml"))):
            tree = ET.parse(xmlf)
            for prog in tree.findall('.//program'):
                name = prog.get('label', 'unknown')
                SECTOR = 512
                num_sectors = int(prog.get('num_partition_sectors', 0))
                phys = int(prog.get('physical_address_in_bytes', 0), 0)
                if num_sectors > 0:
                    img_path = os.path.join(IMAGES, f"{name}.img")
                    partitions.append((name, img_path, phys, num_sectors * SECTOR))
        
        print(f"Found {len(partitions)} partitions from rawprogram XML", flush=True)
        flash_partitions(usb, partitions)
    
    finally:
        usb.close()

if __name__ == "__main__":
    main()
