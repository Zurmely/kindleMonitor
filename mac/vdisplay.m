#import <Foundation/Foundation.h>
#import <CoreGraphics/CoreGraphics.h>
#import <AppKit/AppKit.h>
#import <objc/message.h>
#import <objc/runtime.h>
#include <getopt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/*
 * Kindle Monitor virtual display helper.
 *
 * Creates a real extra macOS display via the private CGVirtualDisplay API
 * (same mechanism BetterDisplay / DeskPad use). The process must stay alive
 * or the display disappears.
 *
 * Usage:
 *   kindle-vdisplay --width 1448 --height 1072 --name "Kindle"
 *   kindle-vdisplay --list
 *
 * Prints one JSON line on stdout, then runs until SIGTERM / stdin EOF.
 */

static void die(const char *msg) {
    fprintf(stderr, "kindle-vdisplay: %s\n", msg);
    exit(1);
}

static unsigned int display_id_of(id display) {
    id val = [display valueForKey:@"displayID"];
    if ([val respondsToSelector:@selector(unsignedIntValue)]) {
        return [val unsignedIntValue];
    }
    return 0;
}

static void place_to_right_of_main(CGDirectDisplayID virtualID) {
    CGDirectDisplayID mainID = CGMainDisplayID();
    CGRect mainB = CGDisplayBounds(mainID);
    int32_t x = (int32_t)(mainB.origin.x + mainB.size.width);
    int32_t y = (int32_t)mainB.origin.y;
    CGDisplayConfigRef cfg = NULL;
    if (CGBeginDisplayConfiguration(&cfg) != kCGErrorSuccess) {
        return;
    }
    CGConfigureDisplayOrigin(cfg, virtualID, x, y);
    CGCompleteDisplayConfiguration(cfg, kCGConfigureForSession);
}

static int list_displays(void) {
    CGDirectDisplayID ids[32];
    uint32_t count = 0;
    if (CGGetOnlineDisplayList(32, ids, &count) != kCGErrorSuccess) {
        die("CGGetOnlineDisplayList failed");
    }
    printf("{\"displays\":[");
    for (uint32_t i = 0; i < count; i++) {
        CGRect b = CGDisplayBounds(ids[i]);
        printf("%s{\"id\":%u,\"x\":%.0f,\"y\":%.0f,\"width\":%.0f,\"height\":%.0f,\"main\":%s}",
               i ? "," : "",
               ids[i],
               b.origin.x, b.origin.y, b.size.width, b.size.height,
               ids[i] == CGMainDisplayID() ? "true" : "false");
    }
    printf("]}\n");
    fflush(stdout);
    return 0;
}

static id create_virtual_display(unsigned int width, unsigned int height,
                                 const char *name, double mm_w, double mm_h) {
    Class Desc = NSClassFromString(@"CGVirtualDisplayDescriptor");
    Class Mode = NSClassFromString(@"CGVirtualDisplayMode");
    Class Settings = NSClassFromString(@"CGVirtualDisplaySettings");
    Class Display = NSClassFromString(@"CGVirtualDisplay");
    if (!Desc || !Mode || !Settings || !Display) {
        die("CGVirtualDisplay classes not found (private CoreGraphics API missing on this macOS)");
    }

    id desc = [[Desc alloc] init];
    if (!desc) {
        die("CGVirtualDisplayDescriptor init failed");
    }
    [desc setValue:[NSString stringWithUTF8String:name] forKey:@"name"];
    /* Allow a 2× pixel mode so we can fall back to Retina-with-correct-points
     * if WindowServer refuses a 1× framebuffer. */
    [desc setValue:@(width * 2) forKey:@"maxPixelsWide"];
    [desc setValue:@(height * 2) forKey:@"maxPixelsHigh"];
    [desc setValue:[NSValue valueWithSize:NSMakeSize(mm_w, mm_h)] forKey:@"sizeInMillimeters"];
    [desc setValue:@(0x6B6D) forKey:@"vendorID"]; /* 'km' */
    [desc setValue:@(0x4B31) forKey:@"productID"]; /* 'K1' */
    /* Unique per resolution so native vs half-DPI are not the same EDID
     * identity; otherwise WindowServer can restore the previous mode. */
    [desc setValue:@((NSUInteger)width * 10000u + (NSUInteger)height) forKey:@"serialNum"];

    SEL setQ = NSSelectorFromString(@"setDispatchQueue:");
    if ([desc respondsToSelector:setQ]) {
        ((void (*)(id, SEL, dispatch_queue_t))objc_msgSend)(desc, setQ, dispatch_get_main_queue());
    } else {
        [desc setValue:dispatch_get_main_queue() forKey:@"queue"];
    }

    id display = ((id (*)(id, SEL, id))objc_msgSend)(
        [Display alloc], NSSelectorFromString(@"initWithDescriptor:"), desc);
    if (!display) {
        die("CGVirtualDisplay initWithDescriptor failed");
    }

    SEL modeInit = NSSelectorFromString(@"initWithWidth:height:refreshRate:");
    id mode = ((id (*)(id, SEL, unsigned int, unsigned int, double))objc_msgSend)(
        [Mode alloc], modeInit, width, height, 60.0);
    if (!mode) {
        die("CGVirtualDisplayMode init failed");
    }

    id settings = [[Settings alloc] init];
    /* Force 1× (points == pixels). KVC @0 is not enough on some macOS
     * versions; WindowServer otherwise creates a Retina ½-point mode
     * (e.g. 724×536 pixels reported as 362×268 points). */
    SEL setHi = NSSelectorFromString(@"setHiDPI:");
    if ([settings respondsToSelector:setHi]) {
        ((void (*)(id, SEL, BOOL))objc_msgSend)(settings, setHi, NO);
    }
    SEL setScale = NSSelectorFromString(@"setUiScale:");
    if ([settings respondsToSelector:setScale]) {
        ((void (*)(id, SEL, unsigned int))objc_msgSend)(settings, setScale, 1);
    }
    @try {
        [settings setValue:@NO forKey:@"hiDPI"];
        [settings setValue:@1 forKey:@"uiScale"];
    } @catch (NSException *e) {
        /* ignore unknown keys */
    }
    [settings setValue:@[mode] forKey:@"modes"];
    /* Re-assert 1× after modes; some builds overwrite hiDPI when modes are set. */
    if ([settings respondsToSelector:setHi]) {
        ((void (*)(id, SEL, BOOL))objc_msgSend)(settings, setHi, NO);
    }
    if ([settings respondsToSelector:setScale]) {
        ((void (*)(id, SEL, unsigned int))objc_msgSend)(settings, setScale, 1);
    }

    BOOL ok = ((BOOL (*)(id, SEL, id))objc_msgSend)(
        display, NSSelectorFromString(@"applySettings:"), settings);
    if (!ok) {
        die("applySettings failed");
    }

    /* If macOS created a Retina ½-point display (724×536 → 362×268), apply a
     * 2× pixel mode with hiDPI so the POINT size matches the request. System
     * Settings / mouse coords then see 724×536 on the 6″ panel (~150 ppi). */
    unsigned int did = display_id_of(display);
    if (did != 0) {
        usleep(200000);
        CGRect b = CGDisplayBounds(did);
        if (b.size.width > 8 && b.size.width <= (CGFloat)width * 0.6) {
            id mode2 = ((id (*)(id, SEL, unsigned int, unsigned int, double))objc_msgSend)(
                [Mode alloc], modeInit, width * 2, height * 2, 60.0);
            id settings2 = [[Settings alloc] init];
            SEL setHi2 = NSSelectorFromString(@"setHiDPI:");
            if ([settings2 respondsToSelector:setHi2]) {
                ((void (*)(id, SEL, BOOL))objc_msgSend)(settings2, setHi2, YES);
            }
            @try {
                [settings2 setValue:@YES forKey:@"hiDPI"];
                [settings2 setValue:@2 forKey:@"uiScale"];
            } @catch (NSException *e) {
            }
            if (mode2) {
                [settings2 setValue:@[mode2] forKey:@"modes"];
                ((BOOL (*)(id, SEL, id))objc_msgSend)(
                    display, NSSelectorFromString(@"applySettings:"), settings2);
            }
        }
    }
    return display;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        unsigned int width = 1448;
        unsigned int height = 1072;
        double mm_w = 122.5;
        double mm_h = 90.7;
        const char *name = "Kindle Display";
        int do_list = 0;

        static struct option opts[] = {
            {"width", required_argument, NULL, 'w'},
            {"height", required_argument, NULL, 'h'},
            {"name", required_argument, NULL, 'n'},
            {"mm-width", required_argument, NULL, 'x'},
            {"mm-height", required_argument, NULL, 'y'},
            {"list", no_argument, NULL, 'l'},
            {0, 0, 0, 0},
        };
        int c;
        while ((c = getopt_long(argc, argv, "w:h:n:x:y:l", opts, NULL)) != -1) {
            switch (c) {
                case 'w': width = (unsigned int)atoi(optarg); break;
                case 'h': height = (unsigned int)atoi(optarg); break;
                case 'n': name = optarg; break;
                case 'x': mm_w = atof(optarg); break;
                case 'y': mm_h = atof(optarg); break;
                case 'l': do_list = 1; break;
                default:
                    fprintf(stderr, "Usage: kindle-vdisplay [--width W] [--height H] [--name N] [--list]\n");
                    return 2;
            }
        }

        if (do_list) {
            return list_displays();
        }
        if (width < 16 || height < 16) {
            die("width/height too small");
        }

        id display = create_virtual_display(width, height, name, mm_w, mm_h);
        unsigned int did = display_id_of(display);
        if (did == 0) {
            /* Give WindowServer a moment to register the display. */
            usleep(250000);
            did = display_id_of(display);
        }
        if (did != 0) {
            place_to_right_of_main(did);
            usleep(150000);
        }

        double bw = 0, bh = 0;
        size_t px = width, py = height;
        if (did != 0) {
            CGRect b = CGDisplayBounds(did);
            bw = b.size.width;
            bh = b.size.height;
            px = CGDisplayPixelsWide(did);
            py = CGDisplayPixelsHigh(did);
        }

        printf("{\"ok\":true,\"display_id\":%u,\"width\":%u,\"height\":%u,"
               "\"bounds_width\":%.0f,\"bounds_height\":%.0f,"
               "\"pixels_wide\":%zu,\"pixels_high\":%zu,\"name\":\"%s\"}\n",
               did, width, height, bw, bh, px, py, name);
        fflush(stdout);

        /* Stay alive: display exists only while this object / process lives.
         * Exit on stdin EOF (parent closed the pipe) or SIGTERM. */
        dispatch_source_t stdinSrc = dispatch_source_create(
            DISPATCH_SOURCE_TYPE_READ, STDIN_FILENO, 0, dispatch_get_main_queue());
        dispatch_source_set_event_handler(stdinSrc, ^{
            char buf[64];
            ssize_t n = read(STDIN_FILENO, buf, sizeof(buf));
            if (n <= 0) {
                CFRunLoopStop(CFRunLoopGetMain());
            }
        });
        dispatch_resume(stdinSrc);

        signal(SIGTERM, SIG_IGN);
        dispatch_source_t sigSrc = dispatch_source_create(
            DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, dispatch_get_main_queue());
        dispatch_source_set_event_handler(sigSrc, ^{
            CFRunLoopStop(CFRunLoopGetMain());
        });
        dispatch_resume(sigSrc);
        signal(SIGINT, SIG_IGN);
        dispatch_source_t intSrc = dispatch_source_create(
            DISPATCH_SOURCE_TYPE_SIGNAL, SIGINT, 0, dispatch_get_main_queue());
        dispatch_source_set_event_handler(intSrc, ^{
            CFRunLoopStop(CFRunLoopGetMain());
        });
        dispatch_resume(intSrc);

        /* Keep `display` retained until runloop ends. */
        CFRunLoopRun();
        (void)display;
    }
    return 0;
}
