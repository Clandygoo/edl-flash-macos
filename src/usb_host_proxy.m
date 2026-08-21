#import <Foundation/Foundation.h>
#import <IOKit/IOKitLib.h>
#import <IOUSBHost/IOUSBHost.h>

static IOUSBHostDevice *usbDevice = nil;
static IOUSBHostInterface *usbInterface = nil;
static IOUSBHostPipe *epOutPipe = nil;
static IOUSBHostPipe *epInPipe = nil;

BOOL openDevice(void) {
    io_iterator_t iter = IO_OBJECT_NULL;
    io_service_t service = IO_OBJECT_NULL;
    kern_return_t kr;
    
    // Find QUSB_BULK device
    CFMutableDictionaryRef matching = IOServiceMatching("IOUSBHostDevice");
    kr = IOServiceGetMatchingServices(kIOMasterPortDefault, matching, &iter);
    if (kr != KERN_SUCCESS) return NO;
    
    while ((service = IOIteratorNext(iter)) != IO_OBJECT_NULL) {
        CFTypeRef vidRef = IORegistryEntrySearchCFProperty(service, kIOServicePlane,
            CFSTR("idVendor"), NULL, kIORegistryIterateRecursively);
        CFTypeRef pidRef = IORegistryEntrySearchCFProperty(service, kIOServicePlane,
            CFSTR("idProduct"), NULL, kIORegistryIterateRecursively);
        if (!vidRef || !pidRef) { IOObjectRelease(service); continue; }
        
        uint32_t vid = 0, pid = 0;
        CFNumberGetValue(vidRef, kCFNumberSInt32Type, &vid);
        CFNumberGetValue(pidRef, kCFNumberSInt32Type, &pid);
        CFRelease(vidRef); CFRelease(pidRef);
        
        if (vid == 0x05C6 && pid == 0x9008) {
            fprintf(stderr, "Found QUSB_BULK device %04x:%04x\n", vid, pid);
            
            usbDevice = [[IOUSBHostDevice alloc] initWithIOService:service
                                       pluginInterfaceVersion:0
                                                error:nil];
            if (!usbDevice) { IOObjectRelease(service); continue; }
            
            kr = [usbDevice openWithOptions:kIOUSBHostOpenOptionExclusive | kIOUSBHostOpenOptionUseDocumentInterface
                                      error:nil];
            if (kr != KERN_SUCCESS) {
                fprintf(stderr, "openWithOptions failed: %d\n", kr);
                IOObjectRelease(service); continue;
            }
            
            // Find interface with EP 0x01 / 0x81
            io_iterator_t ifaceIter = IO_OBJECT_NULL;
            IOOptionBits scanOptions = kIOUSBHostIterateInterfaces;
            kr = [usbDevice createIteratorWithOptions:scanOptions iterator:&ifaceIter error:nil];
            if (kr != KERN_SUCCESS) { IOObjectRelease(service); continue; }
            
            io_service_t ifaceService = IO_OBJECT_NULL;
            while ((ifaceService = IOIteratorNext(ifaceIter)) != IO_OBJECT_NULL) {
                IOUSBHostInterface *iface = [[IOUSBHostInterface alloc] initWithIOService:ifaceService
                                                                        pluginInterfaceVersion:0
                                                                                 error:nil];
                if (!iface) continue;
                
                kr = [iface openWithOptions:kIOUSBHostOpenOptionExclusive error:nil];
                if (kr != KERN_SUCCESS) { IOObjectRelease(ifaceService); continue; }
                
                const USBInterfaceDescriptor *desc = [iface getInterfaceDescriptor:nil];
                fprintf(stderr, "Interface: class=%d proto=%d\n", desc->bInterfaceClass, desc->bInterfaceProtocol);
                
                // Find endpoints
                io_iterator_t epIter = IO_OBJECT_NULL;
                kr = [iface createIteratorWithOptions:kIOUSBHostIterateEndpoints iterator:&epIter error:nil];
                if (kr != KERN_SUCCESS) { [iface close]; IOObjectRelease(ifaceService); continue; }
                
                IOUSBHostPipe *epOut = nil, *epIn = nil;
                io_service_t epService = IO_OBJECT_NULL;
                while ((epService = IOIteratorNext(epIter)) != IO_OBJECT_NULL) {
                    IOUSBHostPipe *pipe = [iface copyPipeWithAddress:epService error:nil];
                    if (!pipe) continue;
                    const USBEndpointDescriptor *epDesc = [pipe getDescriptor:nil];
                    if (epDesc) {
                        fprintf(stderr, "  EP 0x%02X dir=%d max=%d\n",
                            epDesc->bEndpointAddress, epDesc->bmAttributes & 3, epDesc->wMaxPacketSize);
                        if (epDesc->bEndpointAddress == 0x01) epOut = pipe;
                        if (epDesc->bEndpointAddress == 0x81) epIn = pipe;
                    }
                    IOObjectRelease(epService);
                }
                IOObjectRelease(epIter);
                
                if (epOut && epIn) {
                    usbInterface = iface;
                    epOutPipe = epOut;
                    epInPipe = epIn;
                    fprintf(stderr, "Pipes ready: EP_OUT=0x01 EP_IN=0x81\n");
                    IOObjectRelease(ifaceIter);
                    IOObjectRelease(service);
                    return YES;
                }
                
                [iface close];
                IOObjectRelease(ifaceService);
            }
            IOObjectRelease(ifaceIter);
            [usbDevice close];
        }
        IOObjectRelease(service);
    }
    IOObjectRelease(iter);
    return NO;
}

NSData *usbRead(uint32_t timeoutMs) {
    NSMutableData *buf = [NSMutableData dataWithLength:65536];
    NSUInteger transferred = 0;
    NSError *error = nil;
    BOOL ok = [epInPipe sendIORequestWithData:buf
                            bytesTransferred:&transferred
                           completionTimeout:(timeoutMs / 1000.0)
                                       error:&error];
    if (!ok || transferred == 0) {
        fprintf(stderr, "usbRead: ok=%d transferred=%lu err=%s\n",
                ok, (unsigned long)transferred,
                [[error localizedDescription] UTF8String]);
        return nil;
    }
    fprintf(stderr, "usbRead: %lu bytes, first 16:", (unsigned long)transferred);
    const uint8_t *p = buf.bytes;
    for (NSUInteger i = 0; i < 16 && i < transferred; i++) fprintf(stderr, " %02x", p[i]);
    fprintf(stderr, "\n");
    return [buf subdataWithRange:NSMakeRange(0, transferred)];
}

BOOL usbWrite(NSData *data) {
    fprintf(stderr, "usbWrite: %lu bytes, first 16:", (unsigned long)data.length);
    const uint8_t *p = data.bytes;
    for (NSUInteger i = 0; i < 16 && i < data.length; i++) fprintf(stderr, " %02x", p[i]);
    fprintf(stderr, "\n");
    NSMutableData *mdata = [data mutableCopy];
    NSUInteger transferred = 0;
    NSError *error = nil;
    BOOL ok = [epOutPipe sendIORequestWithData:mdata
                             bytesTransferred:&transferred
                            completionTimeout:30.0
                                        error:&error];
    fprintf(stderr, "usbWrite: ok=%d transferred=%lu\n", ok, (unsigned long)transferred);
    return ok;
}

int main(int argc, char *argv[]) {
    @autoreleasepool {
        fprintf(stderr, "Opening USB device...\n");
        if (!openDevice()) {
            fprintf(stderr, "No device found\n");
            fprintf(stdout, "ND"); fflush(stdout);
            return 1;
        }
        fprintf(stdout, "OK"); fflush(stdout);
        
        // Command loop via stdin/stdout
        while (YES) {
            char cmd[4] = {0};
            if (fread(cmd, 1, 1, stdin) != 1) break;
            
            if (cmd[0] == 'Q') break;
            
            if (cmd[0] == 'W') {
                uint32_t len = 0;
                if (fread(&len, 4, 1, stdin) != 1) break;
                NSMutableData *data = [NSMutableData dataWithLength:len];
                if (len > 0 && fread(data.mutableBytes, 1, len, stdin) != len) break;
                BOOL ok = usbWrite(data);
                if (ok) {
                    fprintf(stdout, "OK"); fflush(stdout);
                } else {
                    fprintf(stdout, "ER"); uint32_t e = 0;
                    fwrite(&e, 4, 1, stdout); fflush(stdout);
                }
            } else if (cmd[0] == 'R') {
                uint32_t timeout = 0;
                if (fread(&timeout, 4, 1, stdin) != 1) break;
                NSData *resp = usbRead(timeout);
                if (resp) {
                    fprintf(stdout, "D"); uint32_t len = (uint32_t)resp.length;
                    fwrite(&len, 4, 1, stdout);
                    fwrite(resp.bytes, 1, len, stdout);
                    fflush(stdout);
                } else {
                    fprintf(stdout, "E"); uint32_t e = 1;
                    fwrite(&e, 4, 1, stdout); fflush(stdout);
                }
            }
        }
        [usbDevice close];
        fprintf(stderr, "Done\n");
    }
    return 0;
}
