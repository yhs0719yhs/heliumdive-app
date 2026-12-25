//
//  ISHKernel.h
//  HeliumDive
//
//  Minimal standalone Objective-C wrapper around OpenMinis/ish-arm64.
//  Provides boot, fakefs bind mounts, DNS sync, and exit notifications
//  without OpenMinis's app-internal Offload / rclone dependencies.
//

#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

extern NSNotificationName const ISHProcessExitedNotification;

@interface ISHKernel : NSObject

@property (class, readonly) ISHKernel *shared;
@property (nonatomic, readonly) BOOL isBooted;
@property (nonatomic, copy, nullable) NSDictionary<NSString *, NSString *> *customEnvironment;

/// Initialize kernel and mount fakefs root directory (containing data/ and meta.db).
/// Returns 0 on success or a negative error code on failure.
- (int)bootWithRootPath:(NSString *)rootPath;

/// Bind-mount an external host directory onto a guest fakefs path (creates guest parents if missing).
- (int)bindMountPath:(NSString *)linuxPath toHostPath:(NSString *)hostPath;

/// Refresh host-backed /etc/resolv.conf from iOS system resolver state.
- (void)refreshDns;

@end

NS_ASSUME_NONNULL_END
