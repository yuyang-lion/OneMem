// Open the sibling terminal launcher without interpolating paths into a shell.
#import <Cocoa/Cocoa.h>

int main(int argc, const char **argv) {
    @autoreleasepool {
        NSURL *folder = NSBundle.mainBundle.bundleURL.URLByDeletingLastPathComponent;
        NSURL *entry = [folder URLByAppendingPathComponent:@"OneMem.command"];
        BOOL ready = [NSFileManager.defaultManager isExecutableFileAtPath:entry.path];
        if (argc == 2 && strcmp(argv[1], "--check-entry") == 0)
            return ready ? 0 : 1;
        if (ready && [NSWorkspace.sharedWorkspace openURL:entry]) return 0;
        NSAlert *alert = [[NSAlert alloc] init];
        alert.messageText = @"无法打开 OneMem";
        alert.informativeText = @"请将 OneMem.app 与 OneMem.command 保留在同一安装目录。";
        [alert runModal];
        return 1;
    }
}
