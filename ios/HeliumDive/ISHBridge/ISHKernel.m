//
//  ISHKernel.m
//  HeliumDive
//
//  Minimal standalone OpenMinis/ish-arm64 kernel wrapper for HeliumDive.
//

#import "ISHKernel.h"

NSNotificationName const ISHProcessExitedNotification = @"ISHProcessExited";

#if ISH_ARM64_LINKED

#include <arpa/inet.h>
#include <errno.h>
#include <limits.h>
#include <netdb.h>
#include <netinet/in.h>
#include <os/proc.h>
#include <pthread.h>
#include <resolv.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/stat.h>
#include <sys/ucontext.h>
#include <sys/un.h>
#include <unistd.h>

#include "ish/emu/cpu.h"
#include "ish/fs/dev.h"
#include "ish/fs/devices.h"
#include "ish/fs/fake.h"
#include "ish/fs/fd.h"
#include "ish/fs/path.h"
#include "ish/fs/tty.h"
#include "ish/kernel/calls.h"
#include "ish/kernel/fs.h"
#include "ish/kernel/init.h"
#include "ish/kernel/mm.h"
#include "ish/kernel/task.h"

extern void (*exit_hook)(struct task *task, int code);
extern void (*die_handler)(const char *msg);
extern const char *sock_tmp_prefix;

static void hd_embedded_die_handler(const char *msg) {
    NSLog(@"ISHKernel: fatal guest error: %s", msg ?: "(null)");
    sigset_t all;
    sigfillset(&all);
    pthread_sigmask(SIG_BLOCK, &all, NULL);
    select(0, NULL, NULL, NULL, NULL);
    __builtin_unreachable();
}

#pragma mark - Faults in translated code

// Two guest threads that touch one page during a fork can make the translated code use an address that
// is no longer valid. The emulator expects the program around it to turn that into a fault of the guest,
// which it then repairs. Without this handler every such moment ends the whole app. Follows
// OpenMinis' ISHKernel.m, without its diagnostics.

extern __thread volatile sig_atomic_t in_jit;
extern __thread int ish_thread_marker; // only set on the emulator's own threads
extern __thread volatile addr_t jit_saved_pc;
extern __thread void *volatile jit_frame;
extern void jit_crash_trampoline(void);
extern __thread volatile uint64_t jit_last_host_fault;
extern __thread volatile uint64_t jit_last_x7;
extern __thread volatile uint64_t jit_last_x10;
extern __thread volatile int jit_crash_count;
extern bool jit_crash_sync(void *ucontext) __attribute__((weak_import));

// Written by the same build as the library, so that the offsets fit it.
#include "ish/cpu-offsets.h"

static struct sigaction hd_previous_actions[NSIG];

/// Not ours: whoever was there before gets the signal, as the instruction runs into it again.
static void hd_forward_signal(int sig, siginfo_t *info) {
    struct sigaction previous = {0};
    previous.sa_handler = SIG_DFL;
    if (sig > 0 && sig < NSIG) previous = hd_previous_actions[sig];
    sigaction(sig, &previous, NULL);
    if (info != NULL && (info->si_code == SI_USER || info->si_code == SI_QUEUE)) raise(sig); // sent, will not come again
}

#ifdef __aarch64__
static bool hd_recover(int sig, siginfo_t *info, ucontext_t *uc) {
    if ((sig != SIGSEGV && sig != SIGBUS) || !in_jit) return false;
    // Only code of the current run has its frame in x1. The helpers it calls use x1 for something else.
    uint64_t frame = uc->uc_mcontext->__ss.__x[1];
    if (frame == 0 || frame != (uint64_t)jit_frame) return false;

    // Never go on with a stack that is not this thread's.
    uint64_t exit_sp = *(uint64_t *)(frame + LOCAL_jit_exit_sp);
    uint64_t sp = uc->uc_mcontext->__ss.__sp;
    uint64_t top = (uint64_t)pthread_get_stackaddr_np(pthread_self());
    if (exit_sp == 0 || (exit_sp & 0xf) != 0 || exit_sp < sp || exit_sp > top) return false;

    if (jit_crash_sync) jit_crash_sync(uc);
    uint64_t x7 = uc->uc_mcontext->__ss.__x[7];
    uint64_t x10 = uc->uc_mcontext->__ss.__x[10];
    jit_last_host_fault = (uint64_t)info->si_addr;
    jit_last_x7 = x7;
    jit_last_x10 = x10;
    jit_crash_count++;

    *(uint64_t *)(frame + CPU_segfault_addr) = (x7 - x10) & 0xffffffffffffULL;
    *(bool *)(frame + CPU_segfault_was_write) = (uc->uc_mcontext->__es.__esr & 0x40) != 0; // one byte
    *(uint64_t *)(frame + CPU_pc) = (uint64_t)jit_saved_pc;
    uc->uc_mcontext->__ss.__sp = exit_sp;
    uc->uc_mcontext->__ss.__pc = (uint64_t)jit_crash_trampoline;

    sigset_t again;
    sigemptyset(&again);
    sigaddset(&again, sig);
    pthread_sigmask(SIG_UNBLOCK, &again, NULL);
    return true;
}
#endif

static void hd_crash_handler(int sig, siginfo_t *info, void *context) {
    if (pthread_main_np()) {
        hd_forward_signal(sig, info);
        return;
    }
#ifdef __aarch64__
    if (hd_recover(sig, info, (ucontext_t *)context)) return;
#endif
    if (!ish_thread_marker) {
        hd_forward_signal(sig, info);
        return;
    }

    char text[160];
    int length = snprintf(text, sizeof(text), "\n=== iSH guest thread stopped: signal %d, fault address %p ===\n",
                          sig, info != NULL ? info->si_addr : NULL);
    if (length > 0) write(STDERR_FILENO, text, (size_t)length);
    // This thread sleeps from now on. With the lock held, no process could be started any more.
    if (pthread_equal(pids_lock.owner, pthread_self())) unlock(&pids_lock);
    sigset_t all;
    sigfillset(&all);
    pthread_sigmask(SIG_BLOCK, &all, NULL);
    while (true) select(0, NULL, NULL, NULL, NULL);
}

static void hd_install_crash_handler(void) {
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        struct sigaction action = {0};
        action.sa_sigaction = hd_crash_handler;
        action.sa_flags = SA_SIGINFO | SA_ONSTACK;
        sigemptyset(&action.sa_mask);
        const int signals[] = { SIGSEGV, SIGBUS, SIGILL, SIGTRAP };
        for (size_t i = 0; i < sizeof(signals) / sizeof(signals[0]); i++) {
            sigaction(signals[i], &action, &hd_previous_actions[signals[i]]);
        }
    });
}

/// Keeps a guest that takes ever more memory from getting the whole app ended by iOS.
static void hd_limit_guest_memory(void) {
    size_t available = os_proc_available_memory();
    if (available == 0) return;
    // A guest page is counted as 4 KB but takes a whole page of the phone.
    ish_set_anon_page_limit((long)((double)available * 0.6 / (double)getpagesize()));
}

static int hd_tty_init(struct tty *tty) {
    (void)tty;
    return 0;
}

static void hd_tty_cleanup(struct tty *tty) {
    (void)tty;
}

static int hd_tty_write(struct tty *tty, const void *buf, size_t len, bool blocking) {
    (void)tty; (void)buf; (void)blocking;
    return (int)len;
}

static struct tty_driver_ops hd_console_ops = {
    .init = hd_tty_init,
    .write = hd_tty_write,
    .cleanup = hd_tty_cleanup,
};

DEFINE_TTY_DRIVER(hd_console_driver, &hd_console_ops, TTY_CONSOLE_MAJOR, 8);

static void hd_handle_process_exit(struct task *task, int code) {
    // `task` is the thread that ended last. In a Go program that is rarely the first one, whose number
    // the program was started with.
    struct task *leader = task->group != NULL && task->group->leader != NULL ? task->group->leader : task;
    if (leader->parent != NULL && leader->parent->parent != NULL) {
        return;
    }
    pid_t pid = leader->pid;
    dispatch_async(dispatch_get_main_queue(), ^{
        [[NSNotificationCenter defaultCenter]
            postNotificationName:ISHProcessExitedNotification
                          object:nil
                        userInfo:@{ @"pid": @(pid), @"code": @(code) }];
    });
}

@implementation ISHKernel {
    BOOL _isBooted;
    NSString *_rootPath;
    NSString *_dataPath;
    NSString *_dnsHostPath;
    NSLock *_dnsLock;
}

+ (ISHKernel *)shared {
    static ISHKernel *instance = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        instance = [[ISHKernel alloc] init];
    });
    return instance;
}

- (instancetype)init {
    self = [super init];
    if (self) {
        _isBooted = NO;
        _dnsLock = [[NSLock alloc] init];
    }
    return self;
}

- (BOOL)isBooted {
    return _isBooted;
}

- (int)bootWithRootPath:(NSString *)rootPath {
    if (_isBooted) return 0;

    hd_install_crash_handler();
    die_handler = hd_embedded_die_handler;

    _rootPath = [rootPath copy];
    _dataPath = [rootPath stringByAppendingPathComponent:@"data"];

    int err = mount_root(&fakefs, _dataPath.fileSystemRepresentation);
    if (err < 0) {
        NSLog(@"ISHKernel: mount_root failed: %d", err);
        return err;
    }

    char canonicalDataPath[PATH_MAX];
    if (realpath(_dataPath.fileSystemRepresentation, canonicalDataPath) != NULL) {
        fakefs_set_rootfs_data_path(canonicalDataPath);
    }

    err = become_first_process();
    if (err < 0) {
        NSLog(@"ISHKernel: become_first_process failed: %d", err);
        return err;
    }
    current->thread = pthread_self();

    [self createDeviceNodes];

    do_mount(&procfs, "proc", "/proc", "", 0);
    do_mount(&devptsfs, "devpts", "/dev/pts", "", 0);

    [self mountDnsConfig];

    exit_hook = hd_handle_process_exit;
    setenv("ISH_NETLINK_STUB", "1", 0);
    [self setUpUnixSocketPrefix];

    tty_drivers[TTY_CONSOLE_MAJOR] = &hd_console_driver;
    set_console_device(TTY_CONSOLE_MAJOR, 1);
    (void)create_stdio("/dev/console", TTY_CONSOLE_MAJOR, 1);

    hd_limit_guest_memory();

    _isBooted = YES;
    NSLog(@"ISHKernel: booted successfully at %@", _dataPath);
    return 0;
}

- (void)createDeviceNodes {
    generic_mkdirat(AT_PWD, "/dev", 0755);
    generic_mkdirat(AT_PWD, "/dev/pts", 0755);

    generic_mknodat(AT_PWD, "/dev/tty1", S_IFCHR | 0666, dev_make(TTY_CONSOLE_MAJOR, 1));
    generic_mknodat(AT_PWD, "/dev/tty2", S_IFCHR | 0666, dev_make(TTY_CONSOLE_MAJOR, 2));
    generic_mknodat(AT_PWD, "/dev/tty3", S_IFCHR | 0666, dev_make(TTY_CONSOLE_MAJOR, 3));
    generic_mknodat(AT_PWD, "/dev/tty4", S_IFCHR | 0666, dev_make(TTY_CONSOLE_MAJOR, 4));
    generic_mknodat(AT_PWD, "/dev/tty5", S_IFCHR | 0666, dev_make(TTY_CONSOLE_MAJOR, 5));
    generic_mknodat(AT_PWD, "/dev/tty6", S_IFCHR | 0666, dev_make(TTY_CONSOLE_MAJOR, 6));
    generic_mknodat(AT_PWD, "/dev/tty7", S_IFCHR | 0666, dev_make(TTY_CONSOLE_MAJOR, 7));
    generic_mknodat(AT_PWD, "/dev/tty", S_IFCHR | 0666, dev_make(TTY_ALTERNATE_MAJOR, DEV_TTY_MINOR));
    generic_mknodat(AT_PWD, "/dev/console", S_IFCHR | 0666, dev_make(TTY_ALTERNATE_MAJOR, DEV_CONSOLE_MINOR));
    generic_mknodat(AT_PWD, "/dev/ptmx", S_IFCHR | 0666, dev_make(TTY_ALTERNATE_MAJOR, DEV_PTMX_MINOR));

    generic_mknodat(AT_PWD, "/dev/null", S_IFCHR | 0666, dev_make(MEM_MAJOR, DEV_NULL_MINOR));
    generic_mknodat(AT_PWD, "/dev/zero", S_IFCHR | 0666, dev_make(MEM_MAJOR, DEV_ZERO_MINOR));
    generic_mknodat(AT_PWD, "/dev/full", S_IFCHR | 0666, dev_make(MEM_MAJOR, DEV_FULL_MINOR));
    generic_mknodat(AT_PWD, "/dev/random", S_IFCHR | 0666, dev_make(MEM_MAJOR, DEV_RANDOM_MINOR));
    generic_mknodat(AT_PWD, "/dev/urandom", S_IFCHR | 0666, dev_make(MEM_MAJOR, DEV_URANDOM_MINOR));
}

- (void)setUpUnixSocketPrefix {
#if !TARGET_OS_SIMULATOR
    NSString *tempDir = NSTemporaryDirectory();
    if ([tempDir hasPrefix:@"/private/"]) {
        tempDir = [tempDir substringFromIndex:strlen("/private")];
    }
    NSString *prefix = [tempDir stringByAppendingString:@"ishsock"];
    const char *cPrefix = prefix.UTF8String;
    if (!cPrefix) return;
    size_t maxLen = sizeof(((struct sockaddr_un *)0)->sun_path);
    if (strlen(cPrefix) + 12 >= maxLen) {
        NSLog(@"ISHKernel: unix socket prefix too long (%zu/%zu)", strlen(cPrefix), maxLen);
        return;
    }
    sock_tmp_prefix = strdup(cPrefix);
#endif
}

- (void)mountDnsConfig {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *library = NSSearchPathForDirectoriesInDomains(NSLibraryDirectory, NSUserDomainMask, YES).firstObject;
    if (!library) return;
    NSString *dnsDir = [library stringByAppendingPathComponent:@"HeliumDive/dns"];
    _dnsHostPath = [dnsDir stringByAppendingPathComponent:@"resolv.conf"];
    [fm createDirectoryAtPath:dnsDir withIntermediateDirectories:YES attributes:nil error:nil];
    if (![fm fileExistsAtPath:_dnsHostPath]) {
        [@"nameserver 8.8.8.8\nnameserver 8.8.4.4\n"
            writeToFile:_dnsHostPath atomically:YES encoding:NSUTF8StringEncoding error:nil];
    }
    int err = fakefs_bind_mount("/etc/resolv.conf", _dnsHostPath.fileSystemRepresentation, false);
    if (err < 0) {
        NSLog(@"ISHKernel: DNS bind mount failed (%d); writing via VFS fallback", err);
        struct task *prev = current;
        lock(&pids_lock);
        struct task *initTask = pid_get_task(1);
        unlock(&pids_lock);
        if (initTask) {
            current = initTask;
            NSString *seed = [NSString stringWithContentsOfFile:_dnsHostPath encoding:NSUTF8StringEncoding error:nil];
            if (seed) {
                struct fd *fd = generic_open("/etc/resolv.conf", O_WRONLY_ | O_CREAT_ | O_TRUNC_, 0644);
                if (!IS_ERR(fd)) {
                    fd->ops->write(fd, seed.UTF8String, [seed lengthOfBytesUsingEncoding:NSUTF8StringEncoding]);
                    fd_close(fd);
                }
            }
        }
        current = prev;
        return;
    }
    [self refreshDns];
}

- (void)refreshDns {
    if (!_dnsHostPath) return;
    [_dnsLock lock];
    @try {
        NSMutableString *resolvConf = [NSMutableString string];
        struct __res_state res;
        memset(&res, 0, sizeof(res));
        int written = 0;
        if (res_ninit(&res) == 0) {
            union res_sockaddr_union servers[NI_MAXSERV];
            int count = res_getservers(&res, servers, NI_MAXSERV);
            for (int i = 0; i < count; i++) {
                if (servers[i].sin.sin_len == 0) continue;
                char buf[INET6_ADDRSTRLEN];
                const char *ok = NULL;
                if (servers[i].sin.sin_family == AF_INET) {
                    ok = inet_ntop(AF_INET, &servers[i].sin.sin_addr, buf, sizeof(buf));
                } else if (servers[i].sin.sin_family == AF_INET6) {
                    ok = inet_ntop(AF_INET6, &servers[i].sin6.sin6_addr, buf, sizeof(buf));
                }
                if (ok) {
                    [resolvConf appendFormat:@"nameserver %s\n", buf];
                    written++;
                }
            }
            res_ndestroy(&res);
        }
        if (written == 0) {
            [resolvConf appendString:@"nameserver 8.8.8.8\nnameserver 8.8.4.4\n"];
        }
        [resolvConf writeToFile:_dnsHostPath atomically:YES encoding:NSUTF8StringEncoding error:nil];
    } @finally {
        [_dnsLock unlock];
    }
}

- (void)ensureGuestDirectories:(NSString *)guestPath {
    struct task *prev = current;
    lock(&pids_lock);
    struct task *initTask = pid_get_task(1);
    unlock(&pids_lock);
    if (initTask) {
        current = initTask;
        NSString *acc = @"";
        for (NSString *part in guestPath.pathComponents) {
            if (part.length == 0 || [part isEqualToString:@"/"]) continue;
            acc = [acc stringByAppendingFormat:@"/%@", part];
            generic_mkdirat(AT_PWD, acc.UTF8String, 0755);
        }
    }
    current = prev;
}

- (int)bindMountPath:(NSString *)linuxPath toHostPath:(NSString *)hostPath {
    if (!_isBooted) return -1;
    [[NSFileManager defaultManager] createDirectoryAtPath:hostPath
                              withIntermediateDirectories:YES
                                               attributes:nil
                                                    error:nil];
    [self ensureGuestDirectories:linuxPath];
    int err = fakefs_bind_mount(linuxPath.fileSystemRepresentation,
                                hostPath.fileSystemRepresentation,
                                false);
    if (err < 0) {
        NSLog(@"ISHKernel: bindMount %@ -> %@ failed: %d", linuxPath, hostPath, err);
    }
    return err;
}

@end

#else

@implementation ISHKernel

+ (ISHKernel *)shared {
    static ISHKernel *instance = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        instance = [[ISHKernel alloc] init];
    });
    return instance;
}

- (BOOL)isBooted { return NO; }
- (int)bootWithRootPath:(NSString *)rootPath { (void)rootPath; return -1; }
- (int)bindMountPath:(NSString *)linuxPath toHostPath:(NSString *)hostPath {
    (void)linuxPath; (void)hostPath;
    return -1;
}
- (void)refreshDns {}

@end

#endif
