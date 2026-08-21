CC = clang
OBJC_FLAGS = -framework Foundation -framework IOKit -framework IOUSBHost -fobjc-arc

all: usb_host_proxy

usb_host_proxy: src/usb_host_proxy.m
	$(CC) -o $@ $< $(OBJC_FLAGS)

clean:
	rm -f usb_host_proxy

.PHONY: all clean
