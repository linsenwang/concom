// macOS wakeups only. SDL remains the sole source of mapped button and axis values.
// Pipe protocol: R ready, + attached, - removed, I input changed. No raw data leaves here.
#import <Foundation/Foundation.h>
#import <IOKit/hid/IOHIDManager.h>
#include <fcntl.h>
#include <unistd.h>

static void emit(char event) {
    // Multiple pending wakes can be coalesced. Never block the HID callback.
    if (write(STDOUT_FILENO, &event, 1) < 0 && errno != EAGAIN && errno != EINTR)
        _exit(0);
}

static void attached(void *context, IOReturn result, void *sender, IOHIDDeviceRef device) {
    emit('+');
}

static void removed(void *context, IOReturn result, void *sender, IOHIDDeviceRef device) {
    emit('-');
}

static int property(IOHIDDeviceRef device, CFStringRef key) {
    CFNumberRef number = IOHIDDeviceGetProperty(device, key);
    int value = 0;
    if (number && CFGetTypeID(number) == CFNumberGetTypeID())
        CFNumberGetValue(number, kCFNumberIntType, &value);
    return value;
}

static void input(void *context, IOReturn result, void *sender, IOHIDValueRef value) {
    if (result != kIOReturnSuccess || !value) return;
    IOHIDElementRef element = IOHIDValueGetElement(value);
    // Switch Pro's 0x30 vendor payload changes its packet counter even at rest.
    // Compare the buttons and sticks only. Never interpret these as SDL indices.
    if (IOHIDElementGetUsagePage(element) == 0xff01 &&
        IOHIDElementGetReportID(element) == 0x30 && IOHIDValueGetLength(value) == 48) {
        static IOHIDDeviceRef previous;
        static uint8_t controls[9];
        IOHIDDeviceRef device = IOHIDElementGetDevice(element);
        if (previous == device || (property(device, CFSTR(kIOHIDVendorIDKey)) == 0x057e &&
                                    property(device, CFSTR(kIOHIDProductIDKey)) == 0x2009)) {
            const uint8_t *bytes = IOHIDValueGetBytePtr(value) + 2;
            if (previous == device && !memcmp(controls, bytes, sizeof controls)) return;
            previous = device;
            memcpy(controls, bytes, sizeof controls);
        }
    }
    emit('I');
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        bool watchInput = argc == 2 && !strcmp(argv[1], "--input");
        if (!watchInput && !(argc == 2 && !strcmp(argv[1], "--devices"))) return 64;
        pid_t parent = getppid();
        if (parent <= 1) return 1;
        dispatch_source_t exitWatch = dispatch_source_create(
            DISPATCH_SOURCE_TYPE_PROC, parent, DISPATCH_PROC_EXIT, dispatch_get_main_queue());
        if (!exitWatch) return 1;
        dispatch_source_set_event_handler(exitWatch, ^{ _exit(0); });
        dispatch_resume(exitWatch);
        if (getppid() != parent) return 1;

        fcntl(STDOUT_FILENO, F_SETFL, O_NONBLOCK);
        IOHIDManagerRef manager = IOHIDManagerCreate(NULL, kIOHIDOptionsTypeNone);
        if (!manager) return 1;
        NSArray *matches = @[
            @{@"DeviceUsagePage": @1, @"DeviceUsage": @4},
            @{@"DeviceUsagePage": @1, @"DeviceUsage": @5},
            @{@"DeviceUsagePage": @1, @"DeviceUsage": @8},
        ];
        IOHIDManagerSetDeviceMatchingMultiple(manager, (__bridge CFArrayRef)matches);
        IOHIDManagerRegisterDeviceMatchingCallback(manager, attached, NULL);
        IOHIDManagerRegisterDeviceRemovalCallback(manager, removed, NULL);
        if (watchInput) {
            IOHIDManagerRegisterInputValueCallback(manager, input, NULL);
            if (IOHIDManagerOpen(manager, kIOHIDOptionsTypeNone) != kIOReturnSuccess) return 2;
        }
        IOHIDManagerScheduleWithRunLoop(manager, CFRunLoopGetMain(), kCFRunLoopDefaultMode);
        emit('R');
        CFRunLoopRun();
        CFRelease(manager);
    }
    return 0;
}
