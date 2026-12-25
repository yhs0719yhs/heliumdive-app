//
//  ISHPipeSession.h
//  HeliumDive
//
//  Persistent bidirectional stdio pipe session for running `agy acp` and
//  `agy login --no-browser` inside the embedded OpenMinis/ish-arm64 guest.
//  Unlike ISHShellExecutor (which closes stdin after one buffer), stdin stays
//  open until closeStdin or terminate is called.
//

#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

typedef void (^ISHPipeLineHandler)(NSString *line);
typedef void (^ISHPipeExitHandler)(int32_t exitCode);

@interface ISHPipeSession : NSObject

@property (nonatomic, readonly) int guestPid;
@property (nonatomic, readonly) BOOL isRunning;
@property (nonatomic, copy, nullable) ISHPipeLineHandler stdoutLineHandler;
@property (nonatomic, copy, nullable) ISHPipeLineHandler stderrLineHandler;
@property (nonatomic, copy, nullable) ISHPipeExitHandler exitHandler;

/// Prepare a guest process with persistent stdin/stdout/stderr pipes.
/// `cwd` is applied inside the guest via `/bin/sh -c 'cd "$1" && shift && exec "$@"'`.
- (nullable instancetype)initWithExecutable:(NSString *)executable
                                  arguments:(nullable NSArray<NSString *> *)arguments
                                        cwd:(nullable NSString *)cwd
                                environment:(nullable NSDictionary<NSString *, NSString *> *)environment;

/// Spawn the guest process inside iSH-ARM64. Returns NO if kernel isn't booted or exec fails.
- (BOOL)start;

/// Write UTF-8 bytes (e.g. JSON-RPC line or OAuth code) to the guest's open stdin pipe.
- (BOOL)writeStdin:(NSData *)data;

/// Close the write end of stdin (signals EOF to the guest process).
- (void)closeStdin;

/// Terminate the guest process and its descendants (SIGTERM -> SIGKILL).
- (void)terminate;

@end

/// Extract a `.tar.gz` archive (e.g. bundled `alpine-rootfs.tar.gz`) into `destinationPath`
/// using the iOS system `zlib` library (`-lz`). Preserves file modes and symlinks.
BOOL ISHExtractTarGz(NSString *archivePath,
                     NSString *destinationPath,
                     NSError * _Nullable * _Nullable error);

NS_ASSUME_NONNULL_END
