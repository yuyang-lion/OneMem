#import <Cocoa/Cocoa.h>

@interface Starter : NSObject <NSApplicationDelegate>
@property(nonatomic,strong) NSTask *task;
@property(nonatomic,strong) NSURL *link;
@property(nonatomic,copy) NSString *root;
@property(nonatomic) BOOL testing;
@property(nonatomic,strong) NSDate *start;
@end

@implementation Starter
- (void)stop {
    if (self.task.running) { [self.task terminate]; [self.task waitUntilExit]; }
    self.link = nil;
}
- (void)fail:(NSString *)detail {
    [self stop];
    if (self.testing) { fprintf(stderr,"%s\n",detail.UTF8String); exit(1); }
    NSAlert *a = [NSAlert new];
    a.messageText = @"未能打开 OneMem";
    a.informativeText = detail;
    [a runModal];
    [NSApp terminate:nil];
}
- (void)openPage {
    if (!self.task.running || !self.link || -[self.start timeIntervalSinceNow] >= 3598.0) {
        [self stop];
        [self launch];
        return;
    }
    if (![NSWorkspace.sharedWorkspace openURL:self.link])
        [self fail:@"请检查 Mac 的默认浏览器设置。"];
}
- (void)launch {
    NSString *res = self.root;
    NSTask *task = [NSTask new];
    self.task = task;
    task.executableURL = [NSURL fileURLWithPath:[res stringByAppendingPathComponent:@"runtime/bin/python3.12"]];
#if defined(ONEMEM_DEVELOPMENT_BUNDLE) && defined(ONEMEM_DESKTOP_LAB)
    NSString *entry = @"lab/entry.py";
#else
    NSString *entry = @"launcher.py";
#endif
    NSMutableArray *args = [@[@"-I",@"-B",@"-S",@"-X",@"utf8",[res stringByAppendingPathComponent:entry],
                              @"--desktop", @"--no-open"] mutableCopy];
    task.currentDirectoryURL = [NSURL fileURLWithPath:res];
#ifdef ONEMEM_DEVELOPMENT_BUNDLE
    // The developer shortcuts have separate data directories, no shared settings.
    BOOL local = [NSBundle.mainBundle.bundleIdentifier hasSuffix:@".sqlite"];
    NSString *home = NSHomeDirectory();
    NSString *dataDir = [home stringByAppendingPathComponent:local ? @".config/onemem-sqlite-dev" : @".config/memory-mcp"];
    [args addObjectsFromArray:@[@"--env-file",local ? @"/dev/null" : [dataDir stringByAppendingPathComponent:@".env"]]];
    task.environment = @{@"HOME":home,@"PATH":@"/usr/bin:/bin", @"MEMORY_DATA_DIR":dataDir,
                         @"MEMORY_BACKEND":local ? @"sqlite" : @"weknora"};
#endif
    task.arguments = args;
    NSPipe *out = [NSPipe pipe];
    task.standardOutput = out;
    task.standardInput = NSFileHandle.fileHandleWithNullDevice;
    task.standardError = NSFileHandle.fileHandleWithNullDevice;
    self.start = [NSDate date];
    if (![task launchAndReturnError:NULL]) { [self fail:@"无法启动内置运行环境。"]; return; }
    NSMutableData *data = [NSMutableData data];
    while (data.length < 2048) {
        NSData *part = [out.fileHandleForReading readDataOfLength:1];
        if (!part.length) break;
        [data appendData:part];
        if (*(const char *)part.bytes == '\n') {
            NSString *line = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
            if ([line hasPrefix:@"http://127.0.0.1:"]) {
                NSURL *url = [NSURL URLWithString:[line stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet]];
                if ([url.host isEqualToString:@"127.0.0.1"] && url.port && [url.fragment hasPrefix:@"desktop."] && url.fragment.length >= 40) self.link = url;
                break;
            }
            [data setLength:0];
        }
    }
    if (!self.link || !task.running) {
        [self fail:@"请检查本机配置和数据目录权限。首次安装请打开 OneMem.command 完成设置。"];
        return;
    }
    if (self.testing) return;
    [self openPage];
}
- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    NSMenu *bar = [NSMenu new];
    NSMenuItem *item = [bar addItemWithTitle:@"" action:nil keyEquivalent:@""];
    NSMenu *menu = [NSMenu new];
    NSMenuItem *open = [menu addItemWithTitle:@"重新选择管理模式" action:@selector(openPage) keyEquivalent:@"o"];
    open.target = self;
    [menu addItemWithTitle:@"退出并停止管理页" action:@selector(terminate:) keyEquivalent:@"q"];
    item.submenu = menu;
    NSApp.mainMenu = bar;
    [self launch];
    [NSTimer scheduledTimerWithTimeInterval:5 repeats:YES block:^(NSTimer *timer) {
        if (!self.task.running || -[self.start timeIntervalSinceNow] >= 3600.0) [NSApp terminate:nil];
    }];
}
- (BOOL)applicationShouldHandleReopen:(NSApplication *)sender hasVisibleWindows:(BOOL)visible {
    if (self.link) [self openPage];
    return NO;
}
- (void)applicationWillTerminate:(NSNotification *)notification { [self stop]; }
@end

int main(int argc, const char **argv) {
    @autoreleasepool {
        Starter *s = [Starter new];
#ifdef ONEMEM_DEVELOPMENT_BUNDLE
        s.root = NSBundle.mainBundle.resourcePath;
#else
        NSURL *folder = NSBundle.mainBundle.bundleURL.URLByDeletingLastPathComponent;
        NSURL *entry = [folder URLByAppendingPathComponent:@"OneMem.command"];
        s.root = folder.path;
        NSFileManager *files = NSFileManager.defaultManager;
        if (argc == 2 && strcmp(argv[1], "--check-entry") == 0)
            return [files isExecutableFileAtPath:entry.path] ? 0 : 1;
        NSString *dir = NSProcessInfo.processInfo.environment[@"MEMORY_DATA_DIR"];
        if (!dir.length) dir = [NSHomeDirectory() stringByAppendingPathComponent:@".config/memory-mcp"];
        if (![files fileExistsAtPath:[dir stringByAppendingPathComponent:@".env"]]) {
            if ([NSWorkspace.sharedWorkspace openURL:entry]) return 0;
            [s fail:@"请打开安装目录中的 OneMem.command 完成首次设置。"];
            return 1;
        }
#endif
        if (argc==2 && strcmp(argv[1],"--self-test")==0) {
            s.testing = YES;
            [s launch];
            NSString *origin = [NSString stringWithFormat:@"http://127.0.0.1:%@",s.link.port];
            NSURL *api = [NSURL URLWithString:[origin stringByAppendingString:@"/api/launcher"]];
            NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:api cachePolicy:NSURLRequestReloadIgnoringLocalCacheData timeoutInterval:5];
            request.HTTPMethod = @"POST";
            request.HTTPBody = [@"{}" dataUsingEncoding:NSUTF8StringEncoding];
            [request setValue:origin forHTTPHeaderField:@"Origin"];
            [request setValue:@"application/json" forHTTPHeaderField:@"Content-Type"];
            [request setValue:[@"Bearer " stringByAppendingString:s.link.fragment] forHTTPHeaderField:@"Authorization"];
            NSURLSession *session = [NSURLSession sessionWithConfiguration:NSURLSessionConfiguration.ephemeralSessionConfiguration];
            dispatch_semaphore_t done = dispatch_semaphore_create(0);
            __block BOOL ok = NO;
            [[session dataTaskWithRequest:request completionHandler:^(NSData *body, NSURLResponse *r, NSError *err) {
                NSDictionary *json = body ? [NSJSONSerialization JSONObjectWithData:body options:0 error:NULL] : nil;
                ok = json[@"local"] != nil && [json[@"csrf"] length] >= 32;
#ifdef ONEMEM_DEVELOPMENT_BUNDLE
                ok = ok && [json[@"local"] isEqual:@([NSBundle.mainBundle.bundleIdentifier hasSuffix:@".sqlite"])];
#ifdef ONEMEM_DESKTOP_LAB
                ok = ok && [json[@"lab"] boolValue];
#endif
#endif
                dispatch_semaphore_signal(done);
            }] resume];
            dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,8*NSEC_PER_SEC));
            [s stop];
            printf("Desktop picker %s\n",ok?"PASS":"FAIL");
            return ok?0:1;
        }
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        NSApp.delegate=s;
        [NSApp run];
        [s stop];
        return 0;
    }
}
