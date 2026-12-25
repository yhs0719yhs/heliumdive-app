//
//  ISHPipeSession.m
//  HeliumDive
//
//  Persistent bidirectional stdio bridge for OpenMinis/ish-arm64 + zlib .tar.gz extractor.
//

#import "ISHPipeSession.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

#if ISH_ARM64_LINKED
#import "ISHKernel.h"
#import "ISHShellExecutor.h"
#include "ish/kernel/init.h"
#include "ish/kernel/calls.h"
#include "ish/kernel/task.h"
#include "ish/kernel/signal.h"
#include "ish/kernel/fs.h"
#include "ish/fs/devices.h"
#include "ish/fs/real.h"
#endif

static const int32_t kMaxLineBytes = 16 * 1024 * 1024; // 16 MB JSON-RPC safety cap

#pragma mark - UTF-8 Safe Chunk Decoder

static NSUInteger hd_utf8SeqLen(const uint8_t *b, NSUInteger i, NSUInteger len) {
    uint8_t c = b[i];
    if (c < 0x80) return 1;
    NSUInteger n = 0;
    uint8_t lo = 0x80, hi = 0xBF;
    if (c >= 0xC2 && c <= 0xDF) n = 2;
    else if (c == 0xE0) { n = 3; lo = 0xA0; }
    else if ((c >= 0xE1 && c <= 0xEC) || c == 0xEE || c == 0xEF) n = 3;
    else if (c == 0xED) { n = 3; hi = 0x9F; }
    else if (c == 0xF0) { n = 4; lo = 0x90; }
    else if (c >= 0xF1 && c <= 0xF3) n = 4;
    else if (c == 0xF4) { n = 4; hi = 0x8F; }
    else return 0;
    if (i + n > len) return 0;
    if (b[i + 1] < lo || b[i + 1] > hi) return 0;
    for (NSUInteger k = 2; k < n; k++) {
        if ((b[i + k] & 0xC0) != 0x80) return 0;
    }
    return n;
}

static NSUInteger hd_lastCompleteUTF8Len(const uint8_t *b, NSUInteger len) {
    if (len == 0) return 0;
    NSUInteger i = len;
    while (i > 0 && (b[i - 1] & 0xC0) == 0x80) i--;
    if (i == 0) return 0;
    uint8_t lead = b[i - 1];
    if ((lead & 0x80) == 0) return len;
    NSUInteger want = 0;
    if ((lead & 0xE0) == 0xC0) want = 2;
    else if ((lead & 0xF0) == 0xE0) want = 3;
    else if ((lead & 0xF8) == 0xF0) want = 4;
    else return i - 1;
    return (len - (i - 1) >= want) ? len : (i - 1);
}

static NSString *hd_decodePendingUTF8(NSMutableData *pending, BOOL isFinal) {
    NSUInteger len = pending.length;
    if (len == 0) return @"";
    const uint8_t *b = (const uint8_t *)pending.bytes;
    NSUInteger take = isFinal ? len : hd_lastCompleteUTF8Len(b, len);
    if (!isFinal && take == 0) {
        uint8_t c = b[0];
        NSUInteger want = (c >= 0xC2 && c <= 0xDF) ? 2 : (c >= 0xE0 && c <= 0xEF) ? 3 : (c >= 0xF0 && c <= 0xF4) ? 4 : 0;
        if (want > len) return @"";
        take = len;
    }
    NSString *fast = [[NSString alloc] initWithBytes:b length:take encoding:NSUTF8StringEncoding];
    if (fast) {
        [pending replaceBytesInRange:NSMakeRange(0, take) withBytes:NULL length:0];
        return fast;
    }
    NSMutableString *out = [NSMutableString stringWithCapacity:take];
    NSUInteger runStart = 0;
    for (NSUInteger i = 0; i < take; ) {
        NSUInteger n = hd_utf8SeqLen(b, i, take);
        if (n > 0) { i += n; continue; }
        if (i > runStart) {
            NSString *run = [[NSString alloc] initWithBytes:b + runStart length:i - runStart encoding:NSUTF8StringEncoding];
            if (run) [out appendString:run];
        }
        [out appendString:@"\uFFFD"];
        i += 1;
        runStart = i;
    }
    if (take > runStart) {
        NSString *run = [[NSString alloc] initWithBytes:b + runStart length:take - runStart encoding:NSUTF8StringEncoding];
        if (run) [out appendString:run];
    }
    [pending replaceBytesInRange:NSMakeRange(0, take) withBytes:NULL length:0];
    return out;
}

static int hd_decodeWaitStatus(int status) {
    if (status < 0) return status;
    int low = status & 0x7f;
    if (low == 0) return (status >> 8) & 0xff;
    if (low == 0x7f) return 128 + ((status >> 8) & 0xff);
    return 128 + low;
}

#pragma mark - ISHPipeSession

@implementation ISHPipeSession {
    NSString *_executable;
    NSArray<NSString *> *_arguments;
    NSString *_cwd;
    NSDictionary<NSString *, NSString *> *_environment;

    int _stdinPipe[2];
    int _stdoutPipe[2];
    int _stderrPipe[2];

    _Atomic int32_t _liveReaders;
    _Atomic int32_t _atomicGuestPid;
    _Atomic BOOL _started;
    _Atomic BOOL _completed;
    _Atomic BOOL _didFinalize;
    _Atomic BOOL _stdinClosed;

    dispatch_queue_t _writeQueue;
    dispatch_queue_t _readQueue;
    id _exitObserver;
}

+ (void)initialize {
    if (self == [ISHPipeSession class]) {
        // Closing a pipe while the guest exits must return EPIPE, not terminate the app.
        signal(SIGPIPE, SIG_IGN);
    }
}

- (nullable instancetype)initWithExecutable:(NSString *)executable
                                  arguments:(nullable NSArray<NSString *> *)arguments
                                        cwd:(nullable NSString *)cwd
                                environment:(nullable NSDictionary<NSString *, NSString *> *)environment {
    if (executable.length == 0) return nil;
    if (self = [super init]) {
        _executable = [executable copy];
        _arguments = [arguments copy] ?: @[];
        _cwd = [cwd copy];
        _environment = [environment copy] ?: @{};
        _stdinPipe[0] = _stdinPipe[1] = -1;
        _stdoutPipe[0] = _stdoutPipe[1] = -1;
        _stderrPipe[0] = _stderrPipe[1] = -1;
        _atomicGuestPid = -1;
        _writeQueue = dispatch_queue_create("app.heliumdive.ish.stdin", DISPATCH_QUEUE_SERIAL);
        _readQueue = dispatch_queue_create("app.heliumdive.ish.readers", DISPATCH_QUEUE_CONCURRENT);
    }
    return self;
}

- (int)guestPid {
    return atomic_load(&_atomicGuestPid);
}

- (BOOL)isRunning {
    return atomic_load(&_started) && !atomic_load(&_didFinalize);
}

- (void)dealloc {
    if (_exitObserver) {
        [[NSNotificationCenter defaultCenter] removeObserver:_exitObserver];
        _exitObserver = nil;
    }
    [self closeStdinNow];
    [self closeReadPipesIfNoReaders];
}

- (void)closeStdinNow {
    if (atomic_exchange(&_stdinClosed, YES)) return;
    @synchronized(self) {
        if (_stdinPipe[1] >= 0) {
            close(_stdinPipe[1]);
            _stdinPipe[1] = -1;
        }
    }
}

- (void)closeAllPipesOnFailure {
    @synchronized(self) {
        int *pairs[3] = { _stdinPipe, _stdoutPipe, _stderrPipe };
        for (int p = 0; p < 3; p++) {
            if (pairs[p][0] >= 0) { close(pairs[p][0]); pairs[p][0] = -1; }
            if (pairs[p][1] >= 0) { close(pairs[p][1]); pairs[p][1] = -1; }
        }
    }
}

- (void)closeReadPipesIfNoReaders {
    if (atomic_load(&_liveReaders) > 0) return;
    @synchronized(self) {
        if (_stdoutPipe[0] >= 0) { close(_stdoutPipe[0]); _stdoutPipe[0] = -1; }
        if (_stderrPipe[0] >= 0) { close(_stderrPipe[0]); _stderrPipe[0] = -1; }
    }
}

- (BOOL)start {
#if !ISH_ARM64_LINKED
    return NO;
#else
    if (atomic_exchange(&_started, YES)) return NO;
    if (!ISHKernel.shared.isBooted) {
        atomic_store(&_started, NO);
        return NO;
    }

    if (pipe(_stdinPipe) < 0 || pipe(_stdoutPipe) < 0 || pipe(_stderrPipe) < 0) {
        [self closeAllPipesOnFailure];
        atomic_store(&_started, NO);
        return NO;
    }
    fcntl(_stdoutPipe[0], F_SETFL, O_NONBLOCK);
    fcntl(_stderrPipe[0], F_SETFL, O_NONBLOCK);

    // Register exit observer BEFORE starting task so fast exits cannot be missed.
    __weak typeof(self) weakSelf = self;
    _exitObserver = [[NSNotificationCenter defaultCenter]
        addObserverForName:ISHProcessExitedNotification
                    object:nil
                     queue:nil
                usingBlock:^(NSNotification *note) {
                    ISHPipeSession *strong = weakSelf;
                    if (!strong) return;
                    int pid = [note.userInfo[@"pid"] intValue];
                    int myPid = atomic_load(&strong->_atomicGuestPid);
                    if (pid != myPid || pid <= 0) return;
                    int rawStatus = [note.userInfo[@"code"] intValue];
                    int exitCode = hd_decodeWaitStatus(rawStatus);
                    // Drain pipe tails for 150ms before signaling completion.
                    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 150 * NSEC_PER_MSEC),
                                   dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
                        [strong finalizeWithExitCode:exitCode];
                    });
                }];

    struct task *saved_current = current;
    int err = become_new_init_child();
    if (err < 0) {
        current = saved_current;
        [self removeExitObserver];
        [self closeAllPipesOnFailure];
        atomic_store(&_started, NO);
        return NO;
    }

    struct task *task = current;
    if (!task || !task->files || task->files->size <= 2) {
        current = saved_current;
        [self removeExitObserver];
        [self closeAllPipesOnFailure];
        atomic_store(&_started, NO);
        return NO;
    }

    // Bind stdin(0), stdout(1), stderr(2) to host pipes through realfs_fdops.
    struct fd *inFd = adhoc_fd_create(&realfs_fdops);
    struct fd *outFd = adhoc_fd_create(&realfs_fdops);
    struct fd *errFd = adhoc_fd_create(&realfs_fdops);
    int guestIn = dup(_stdinPipe[0]);
    int guestOut = dup(_stdoutPipe[1]);
    int guestErr = dup(_stderrPipe[1]);

    if (!inFd || !outFd || !errFd || guestIn < 0 || guestOut < 0 || guestErr < 0) {
        if (guestIn >= 0) close(guestIn);
        if (guestOut >= 0) close(guestOut);
        if (guestErr >= 0) close(guestErr);
        if (inFd) { inFd->real_fd = -1; fd_close(inFd); }
        if (outFd) { outFd->real_fd = -1; fd_close(outFd); }
        if (errFd) { errFd->real_fd = -1; fd_close(errFd); }
        current = saved_current;
        [self removeExitObserver];
        [self closeAllPipesOnFailure];
        atomic_store(&_started, NO);
        return NO;
    }

    inFd->real_fd = guestIn;
    outFd->real_fd = guestOut;
    errFd->real_fd = guestErr;
    struct fd *oldFds[3] = { task->files->files[0], task->files->files[1], task->files->files[2] };
    task->files->files[0] = inFd;
    task->files->files[1] = outFd;
    task->files->files[2] = errFd;
    for (int i = 0; i < 3; i++) {
        if (oldFds[i]) fd_close(oldFds[i]);
    }

    // Close guest-side duplicates in parent; host keeps _stdinPipe[1], _stdoutPipe[0], _stderrPipe[0].
    close(_stdinPipe[0]);  _stdinPipe[0] = -1;
    close(_stdoutPipe[1]); _stdoutPipe[1] = -1;
    close(_stderrPipe[1]); _stderrPipe[1] = -1;

    // Build argv (optionally changing cwd via `/bin/sh -c 'cd "$1" && shift && exec "$@"' --`).
    const char *execPathC = NULL;
    NSMutableArray<NSString *> *fullArgs = [NSMutableArray array];
    if (_cwd.length > 0) {
        execPathC = "/bin/sh";
        [fullArgs addObject:@"/bin/sh"];
        [fullArgs addObject:@"-c"];
        [fullArgs addObject:@"cd \"$1\" && shift && exec \"$@\""];
        [fullArgs addObject:@"--"];
        [fullArgs addObject:_cwd];
        [fullArgs addObject:_executable];
        [fullArgs addObjectsFromArray:_arguments];
    } else {
        execPathC = _executable.UTF8String;
        [fullArgs addObject:_executable];
        [fullArgs addObjectsFromArray:_arguments];
    }

    char argv_buf[16384];
    size_t pos = 0;
    int argc = 0;
    for (NSString *arg in fullArgs) {
        const char *str = arg.UTF8String ?: "";
        size_t len = strlen(str) + 1;
        if (pos + len >= sizeof(argv_buf) - 1) {
            current = saved_current;
            [self removeExitObserver];
            [self closeAllPipesOnFailure];
            atomic_store(&_started, NO);
            return NO;
        }
        memcpy(argv_buf + pos, str, len);
        pos += len;
        argc++;
    }
    argv_buf[pos] = '\0';

    // Build envp with OpenMinis/ish-arm64 compatibility defaults (required for Go/OpenSSL stability).
    char envp_buf[8192];
    size_t envp_pos = 0;
#define HD_ENV_PUT(s) do { \
    const char *_s = (s); \
    size_t _len = strlen(_s) + 1; \
    if (envp_pos + _len < sizeof(envp_buf) - 2) { \
        memcpy(envp_buf + envp_pos, _s, _len); \
        envp_pos += _len; \
    } \
} while (0)

#define HD_ENV_DEFAULT(nsKey, kv) do { \
    if (!_environment[(nsKey)]) { \
        HD_ENV_PUT((kv)); \
    } \
} while (0)

    HD_ENV_DEFAULT(@"TERM", "TERM=xterm-256color");
    HD_ENV_DEFAULT(@"HOME", "HOME=/root");
    HD_ENV_DEFAULT(@"PATH", "PATH=/root/.heliumdive/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin");
    HD_ENV_DEFAULT(@"LANG", "LANG=C.UTF-8");
    HD_ENV_DEFAULT(@"CHARSET", "CHARSET=UTF-8");
    HD_ENV_DEFAULT(@"OPENSSL_armcap", "OPENSSL_armcap=0");
    HD_ENV_DEFAULT(@"GODEBUG", "GODEBUG=asyncpreemptoff=1");
    HD_ENV_DEFAULT(@"GOMAXPROCS", "GOMAXPROCS=2");
    HD_ENV_DEFAULT(@"PYTHONMALLOC", "PYTHONMALLOC=malloc");
    HD_ENV_DEFAULT(@"NO_COLOR", "NO_COLOR=1");

    if (!_environment[@"TZ"]) {
        NSInteger secs = [NSTimeZone systemTimeZone].secondsFromGMT;
        NSInteger hrs = secs / 3600;
        NSInteger mins = labs(secs % 3600) / 60;
        NSString *tzEnv = (mins != 0)
            ? [NSString stringWithFormat:@"TZ=LCL%+ld:%02ld", (long)-hrs, (long)mins]
            : [NSString stringWithFormat:@"TZ=LCL%+ld", (long)-hrs];
        HD_ENV_PUT(tzEnv.UTF8String);
    }

    for (NSString *key in _environment) {
        NSString *val = _environment[key];
        NSString *entry = [NSString stringWithFormat:@"%@=%@", key, val];
        HD_ENV_PUT(entry.UTF8String);
    }
    envp_buf[envp_pos] = '\0';
#undef HD_ENV_DEFAULT
#undef HD_ENV_PUT

    err = do_execve(execPathC, argc, argv_buf, envp_buf);
    if (err < 0) {
        current = saved_current;
        [self removeExitObserver];
        [self closeAllPipesOnFailure];
        atomic_store(&_started, NO);
        return NO;
    }

    atomic_store(&_atomicGuestPid, task->pid);
    if (task_start(task) < 0) {
        atomic_store(&_atomicGuestPid, -1);
        current = saved_current;
        [self removeExitObserver];
        [self closeAllPipesOnFailure];
        atomic_store(&_started, NO);
        return NO;
    }
    current = saved_current;

    [self startReaderOnFd:_stdoutPipe[0] isStdErr:NO];
    [self startReaderOnFd:_stderrPipe[0] isStdErr:YES];
    return YES;
#endif
}

- (void)removeExitObserver {
    if (_exitObserver) {
        [[NSNotificationCenter defaultCenter] removeObserver:_exitObserver];
        _exitObserver = nil;
    }
}

- (BOOL)writeStdin:(NSData *)data {
    if (data.length == 0) return YES;
    if (!self.isRunning || atomic_load(&_stdinClosed)) return NO;

    NSData *copy = [data copy];
    __block BOOL ok = NO;
    dispatch_sync(_writeQueue, ^{
        int fd = -1;
        @synchronized(self) {
            fd = self->_stdinPipe[1];
        }
        if (fd < 0 || atomic_load(&self->_stdinClosed)) {
            ok = NO;
            return;
        }
        const uint8_t *bytes = (const uint8_t *)copy.bytes;
        size_t remaining = copy.length;
        while (remaining > 0) {
            ssize_t n = write(fd, bytes, remaining);
            if (n > 0) {
                bytes += n;
                remaining -= (size_t)n;
                continue;
            }
            if (n < 0 && errno == EINTR) continue;
            ok = NO;
            return;
        }
        ok = YES;
    });
    return ok;
}

- (void)closeStdin {
    dispatch_async(_writeQueue, ^{
        [self closeStdinNow];
    });
}

- (void)terminate {
    [self closeStdinNow];
#if ISH_ARM64_LINKED
    int pid = atomic_load(&_atomicGuestPid);
    if (pid > 0) {
        [ISHShellExecutor killProcessGroup:pid];
    }
#endif
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 300 * NSEC_PER_MSEC),
                   dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        [self finalizeWithExitCode:-1];
    });
}

- (void)finalizeWithExitCode:(int32_t)exitCode {
    if (atomic_exchange(&_didFinalize, YES)) return;
    atomic_store(&_completed, YES);
    [self removeExitObserver];
    [self closeStdinNow];
    [self closeReadPipesIfNoReaders];

    ISHPipeExitHandler handler = self.exitHandler;
    self.stdoutLineHandler = nil;
    self.stderrLineHandler = nil;
    self.exitHandler = nil;
    if (handler) {
        handler(exitCode);
    }
}

- (void)startReaderOnFd:(int)fd isStdErr:(BOOL)isStdErr {
    atomic_fetch_add(&_liveReaders, 1);
    dispatch_async(_readQueue, ^{
        @try {
            [self readLoopOnFd:fd isStdErr:isStdErr];
        } @finally {
            int32_t left = atomic_fetch_sub(&_liveReaders, 1) - 1;
            if (left <= 0 && atomic_load(&self->_completed)) {
                [self closeReadPipesIfNoReaders];
            } else if (!isStdErr) {
                // Nothing can come any more. If the news of the exit got lost, do not wait for it forever.
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC),
                               dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
                    [self finalizeWithExitCode:-1];
                });
            }
        }
    });
}

- (void)readLoopOnFd:(int)fd isStdErr:(BOOL)isStdErr {
    uint8_t buf[8192];
    NSMutableData *pendingBytes = [NSMutableData data];
    NSMutableString *lineBuffer = [NSMutableString string];
    struct pollfd pfd = { .fd = fd, .events = POLLIN };

    while (!atomic_load(&_completed)) {
        int pr = poll(&pfd, 1, 250);
        if (pr < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (pr == 0) continue;

        if (pfd.revents & (POLLIN | POLLHUP | POLLERR)) {
            ssize_t n = read(fd, buf, sizeof(buf));
            if (n > 0) {
                [pendingBytes appendBytes:buf length:(NSUInteger)n];
                NSString *chunk = hd_decodePendingUTF8(pendingBytes, NO);
                if (chunk.length > 0) {
                    [self emitLinesFromChunk:chunk buffer:lineBuffer isStdErr:isStdErr flushTail:NO];
                }
            } else if (n == 0) {
                break; // EOF
            } else if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
                break;
            }
        }
    }

    NSString *tail = hd_decodePendingUTF8(pendingBytes, YES);
    if (tail.length > 0) {
        [lineBuffer appendString:tail];
    }
    if (lineBuffer.length > 0) {
        [self emitLinesFromChunk:@"" buffer:lineBuffer isStdErr:isStdErr flushTail:YES];
    }
}

- (void)emitLinesFromChunk:(NSString *)chunk
                    buffer:(NSMutableString *)lineBuffer
                  isStdErr:(BOOL)isStdErr
                 flushTail:(BOOL)flushTail {
    if (chunk.length > 0) {
        [lineBuffer appendString:chunk];
    }
    while (YES) {
        NSRange nl = [lineBuffer rangeOfString:@"\n"];
        if (nl.location == NSNotFound) break;
        NSString *line = [lineBuffer substringToIndex:nl.location];
        if ([line hasSuffix:@"\r"]) {
            line = [line substringToIndex:line.length - 1];
        }
        [lineBuffer deleteCharactersInRange:NSMakeRange(0, nl.location + 1)];
        ISHPipeLineHandler cb = isStdErr ? self.stderrLineHandler : self.stdoutLineHandler;
        if (cb) cb(line);
    }
    if (flushTail && lineBuffer.length > 0) {
        NSString *line = [lineBuffer copy];
        [lineBuffer setString:@""];
        if ([line hasSuffix:@"\r"]) {
            line = [line substringToIndex:line.length - 1];
        }
        ISHPipeLineHandler cb = isStdErr ? self.stderrLineHandler : self.stdoutLineHandler;
        if (cb) cb(line);
    } else if ((int32_t)lineBuffer.length > kMaxLineBytes) {
        // Guard memory against an unbounded line without newline.
        [lineBuffer setString:@""];
    }
}

@end

#pragma mark - Pure-C / zlib .tar.gz Extractor for Alpine Rootfs

static BOOL hd_readExactGz(gzFile gz, void *buf, size_t n) {
    uint8_t *dst = (uint8_t *)buf;
    size_t got = 0;
    while (got < n) {
        int chunk = gzread(gz, dst + got, (unsigned int)MIN(n - got, (size_t)65536));
        if (chunk <= 0) return NO;
        got += (size_t)chunk;
    }
    return YES;
}

static long long hd_parseOctal(const char *s, size_t n) {
    long long val = 0;
    for (size_t i = 0; i < n; i++) {
        char c = s[i];
        if (c == '\0' || c == ' ') {
            if (val > 0) break;
            continue;
        }
        if (c < '0' || c > '7') return -1;
        val = (val << 3) + (c - '0');
    }
    return val;
}

static BOOL hd_isSafeRelativePath(NSString *rel) {
    if (rel.length == 0 || [rel hasPrefix:@"/"]) return NO;
    for (NSString *part in [rel pathComponents]) {
        if ([part isEqualToString:@".."]) return NO;
    }
    return YES;
}

static NSError *hd_tarError(NSString *msg) {
    return [NSError errorWithDomain:@"ISHExtractTarGz"
                               code:1
                           userInfo:@{ NSLocalizedDescriptionKey: msg }];
}

BOOL ISHExtractTarGz(NSString *archivePath,
                     NSString *destinationPath,
                     NSError * _Nullable * _Nullable error) {
    NSFileManager *fm = [NSFileManager defaultManager];
    if (![fm createDirectoryAtPath:destinationPath withIntermediateDirectories:YES attributes:nil error:error]) {
        return NO;
    }
    gzFile gz = gzopen(archivePath.UTF8String, "rb");
    if (!gz) {
        if (error) *error = hd_tarError(@"alpine-rootfs.tar.gz를 열지 못했습니다.");
        return NO;
    }

    BOOL ok = YES;
    NSString *longName = nil;
    NSString *longLink = nil;
    uint8_t header[512];
    uint8_t copyBuf[65536];

    while (YES) {
        if (!hd_readExactGz(gz, header, 512)) {
            break;
        }
        BOOL allZero = YES;
        for (int i = 0; i < 512; i++) {
            if (header[i] != 0) { allZero = NO; break; }
        }
        if (allZero) break;

        long long fileSize = hd_parseOctal((const char *)(header + 124), 12);
        long long mode = hd_parseOctal((const char *)(header + 100), 8);
        if (fileSize < 0) {
            if (error) *error = hd_tarError(@"tar 헤더 크기가 손상되었습니다.");
            ok = NO;
            break;
        }
        char typeflag = (char)header[156];

        char nameBuf[101]; memcpy(nameBuf, header, 100); nameBuf[100] = '\0';
        char prefixBuf[156]; memcpy(prefixBuf, header + 345, 155); prefixBuf[155] = '\0';
        char linkBuf[101]; memcpy(linkBuf, header + 157, 100); linkBuf[100] = '\0';

        NSString *name = longName;
        if (!name) {
            NSString *base = [NSString stringWithUTF8String:nameBuf] ?: @"";
            NSString *prefix = [NSString stringWithUTF8String:prefixBuf] ?: @"";
            name = prefix.length > 0 ? [prefix stringByAppendingPathComponent:base] : base;
        }
        NSString *linkTarget = longLink ?: ([NSString stringWithUTF8String:linkBuf] ?: @"");
        longName = nil;
        longLink = nil;

        // GNU LongName ('L') / LongLink ('K')
        if (typeflag == 'L' || typeflag == 'K') {
            NSMutableData *meta = [NSMutableData dataWithLength:(NSUInteger)fileSize];
            if (fileSize > 0 && !hd_readExactGz(gz, meta.mutableBytes, (size_t)fileSize)) {
                ok = NO;
                break;
            }
            size_t pad = (size_t)((512 - (fileSize % 512)) % 512);
            if (pad > 0 && !hd_readExactGz(gz, copyBuf, pad)) { ok = NO; break; }
            NSString *str = [[NSString alloc] initWithBytes:meta.bytes
                                                     length:meta.length > 0 && ((const char *)meta.bytes)[meta.length - 1] == '\0' ? meta.length - 1 : meta.length
                                                   encoding:NSUTF8StringEncoding];
            if (typeflag == 'L') longName = str;
            else longLink = str;
            continue;
        }

        // Normalize leading "./"
        while ([name hasPrefix:@"./"]) name = [name substringFromIndex:2];
        size_t pad = (size_t)((512 - (fileSize % 512)) % 512);

        if (typeflag == 'x' || typeflag == 'g' || name.length == 0 || [name isEqualToString:@"."]) {
            long long skip = fileSize + (long long)pad;
            while (skip > 0) {
                size_t want = (size_t)MIN(skip, (long long)sizeof(copyBuf));
                if (!hd_readExactGz(gz, copyBuf, want)) { ok = NO; break; }
                skip -= (long long)want;
            }
            if (!ok) break;
            continue;
        }

        if (!hd_isSafeRelativePath(name)) {
            if (error) *error = hd_tarError([NSString stringWithFormat:@"안전하지 않은 압축 경로 차단: %@", name]);
            ok = NO;
            break;
        }

        NSString *outPath = [destinationPath stringByAppendingPathComponent:name];
        NSString *parentDir = [outPath stringByDeletingLastPathComponent];
        [fm createDirectoryAtPath:parentDir withIntermediateDirectories:YES attributes:nil error:nil];

        if (typeflag == '5') {
            [fm createDirectoryAtPath:outPath withIntermediateDirectories:YES attributes:nil error:nil];
            if (mode > 0) chmod(outPath.UTF8String, (mode_t)mode);
        } else if (typeflag == '2') {
            unlink(outPath.UTF8String);
            symlink(linkTarget.UTF8String, outPath.UTF8String);
        } else if (typeflag == '1') {
            if (hd_isSafeRelativePath(linkTarget)) {
                NSString *targetFull = [destinationPath stringByAppendingPathComponent:linkTarget];
                unlink(outPath.UTF8String);
                link(targetFull.UTF8String, outPath.UTF8String);
            }
        } else if (typeflag == '0' || typeflag == '\0') {
            unlink(outPath.UTF8String);
            int fd = open(outPath.UTF8String, O_WRONLY | O_CREAT | O_TRUNC, mode > 0 ? (mode_t)mode : 0644);
            if (fd < 0) {
                if (error) *error = hd_tarError([NSString stringWithFormat:@"파일 생성 실패: %@", name]);
                ok = NO;
                break;
            }
            long long left = fileSize;
            while (left > 0) {
                size_t want = (size_t)MIN(left, (long long)sizeof(copyBuf));
                if (!hd_readExactGz(gz, copyBuf, want)) { ok = NO; break; }
                size_t off = 0;
                while (off < want) {
                    ssize_t w = write(fd, copyBuf + off, want - off);
                    if (w <= 0) { ok = NO; break; }
                    off += (size_t)w;
                }
                if (!ok) break;
                left -= (long long)want;
            }
            close(fd);
            if (!ok) break;
            if (pad > 0 && !hd_readExactGz(gz, copyBuf, pad)) { ok = NO; break; }
            if (mode > 0) chmod(outPath.UTF8String, (mode_t)mode);
            continue;
        }

        if (pad > 0 && !hd_readExactGz(gz, copyBuf, pad)) { ok = NO; break; }
    }

    gzclose(gz);
    return ok;
}
