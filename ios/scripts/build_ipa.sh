#!/usr/bin/env bash
set -euo pipefail

# Builds an unsigned HeliumDive.ipa for SideStore on macOS (Xcode 16+).
# When BUILD_ISH=1 (default in CI), clones OpenMinis/ish-arm64 + OpenMinis iSH ObjC wrappers,
# generates minimal standalone shims (no CrashSignalHandler / Minis-Swift dependencies),
# bundles Alpine aarch64 fakefs (`alpine-rootfs.tar.gz`) + `libvdso.so.elf`, and links
# `ISHPipeSession` for persistent bidirectional stdio pipes with `agy acp`.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BUILD_DIR="$IOS_DIR/build"
ISH_SRC="$BUILD_DIR/OpenMinis"
STAGED_DIR="$BUILD_DIR/ish_staged"
OUT_IPA="$IOS_DIR/HeliumDive.ipa"
PROJECT_SPEC="$IOS_DIR/project.yml"
OPENMINIS_COMMIT="${OPENMINIS_COMMIT:-91901db77349579890c2449d607a19e93caf5274}"

mkdir -p "$BUILD_DIR"

export ISH_SWIFT_FLAGS=""
export ISH_OBJC_DEFS=""
export ISH_LDFLAGS=""
export ISH_INCLUDE_DIR=""
export ISH_LIBS_DIR=""

if [[ "${BUILD_ISH:-0}" == "1" || "${BUILD_ISH:-0}" == "true" ]]; then
    echo ">>> Preparing OpenMinis/ish-arm64 static libraries & Alpine aarch64 rootfs..."
    # A fixed version: ISHKernel.m and ISHPipeSession.m reach into the emulator and fit this one.
    if [[ ! -d "$ISH_SRC/.git" ]]; then
        git init -q "$ISH_SRC"
        git -C "$ISH_SRC" remote add origin https://github.com/OpenMinis/OpenMinis.git
    fi
    git -C "$ISH_SRC" fetch --depth 1 origin "$OPENMINIS_COMMIT"
    git -C "$ISH_SRC" checkout -q --detach FETCH_HEAD
    git -C "$ISH_SRC" submodule update --init --depth 1 deps/ish
    echo ">>> OpenMinis $(git -C "$ISH_SRC" rev-parse HEAD), ish $(git -C "$ISH_SRC/deps/ish" rev-parse HEAD)"

    if [[ -d "/opt/homebrew/opt/lld/bin" ]]; then
        export PATH="$PATH:/opt/homebrew/opt/lld/bin"
    fi
    (cd "$ISH_SRC/deps" && ./build_ish.sh release)
    if [[ -d "/opt/homebrew/opt/libarchive/lib/pkgconfig" ]]; then
        export PKG_CONFIG_PATH="/opt/homebrew/opt/libarchive/lib/pkgconfig:${PKG_CONFIG_PATH:-}"
        export LDFLAGS="-L/opt/homebrew/opt/libarchive/lib ${LDFLAGS:-}"
        export CPPFLAGS="-I/opt/homebrew/opt/libarchive/include ${CPPFLAGS:-}"
    fi
    (cd "$ISH_SRC/deps" && ./prepare_alpine_rootfs.sh 3.21)

    rm -rf "$STAGED_DIR"
    mkdir -p "$STAGED_DIR/iSH" "$STAGED_DIR/Diagnostics" "$STAGED_DIR/Resources"

    # Copy only OpenMinis's ISHShellExecutor wrapper; HeliumDive supplies its own
    # minimal standalone ISHKernel.{h,m} (no Offload / rclone dependencies).
    cp "$ISH_SRC/src/ios/iSH/ISHShellExecutor.h" "$STAGED_DIR/iSH/"
    cp "$ISH_SRC/src/ios/iSH/ISHShellExecutor.m" "$STAGED_DIR/iSH/"

    # Minimal standalone shims replacing OpenMinis's app-internal Diagnostics & proxy classes.
    cat > "$STAGED_DIR/Diagnostics/CrashSignalHandler.h" << 'EOF'
#ifndef HD_CRASH_SIGNAL_HANDLER_SHIM_H
#define HD_CRASH_SIGNAL_HANDLER_SHIM_H
#include <signal.h>
#define MINIS_DIAG_CANARIES(tag, a, b)
#define MINIS_DIAG_GUARD_PAGE(name, sec)
#define MINIS_DIAG_GUARD_PAGE_BSS(name)
static inline void minis_crash_signal_record(int sig, siginfo_t *info, void *ctx, const char *tag) {
    (void)sig; (void)info; (void)ctx; (void)tag;
}
static inline void minis_ish_diag_borrow_begin(void) {}
static inline void minis_ish_diag_borrow_end(void) {}
static inline void minis_diag_note_guest_fork(void) {}
static inline void minis_diag_note_task_info_call(void) {}
#endif
EOF

    cat > "$STAGED_DIR/Diagnostics/CrashSignalPolicy.h" << 'EOF'
#ifndef HD_CRASH_SIGNAL_POLICY_SHIM_H
#define HD_CRASH_SIGNAL_POLICY_SHIM_H
#include <signal.h>
static inline void minis_signal_finish(int sig, siginfo_t *info, void *ctx) {
    (void)sig; (void)info; (void)ctx;
    _exit(128 + sig);
}
#endif
EOF

    cat > "$STAGED_DIR/iSH/Minis-Swift.h" << 'EOF'
#import <Foundation/Foundation.h>
@interface MinisContainerDns : NSObject
+ (nullable NSString *)customResolvConfForKernel;
@end
@interface MinisNetworkShellEnvironment : NSObject
+ (nonnull NSDictionary<NSString *, NSString *> *)proxyVariables;
@end
EOF

    cat > "$STAGED_DIR/iSH/MinisShims.m" << 'EOF'
#import "Minis-Swift.h"
@implementation MinisContainerDns
+ (nullable NSString *)customResolvConfForKernel { return nil; }
@end
@implementation MinisNetworkShellEnvironment
+ (nonnull NSDictionary<NSString *, NSString *> *)proxyVariables { return @{}; }
@end
EOF

    # Pack Alpine fakefs contents directly at archive root (`data/` + `meta.db`) for ISHExtractTarGz.
    COPYFILE_DISABLE=1 tar -czf "$STAGED_DIR/Resources/alpine-rootfs.tar.gz" \
        --exclude='*.db-shm' --exclude='*.db-wal' \
        -C "$ISH_SRC/deps/resources/alpine-rootfs" .
    if [[ -f "$ISH_SRC/deps/resources/libvdso.so.elf" ]]; then
        cp "$ISH_SRC/deps/resources/libvdso.so.elf" "$STAGED_DIR/Resources/"
    fi

    # Write a generated XcodeGen spec that includes the staged iSH ObjC wrappers & resources.
    PROJECT_SPEC="$BUILD_DIR/project.ci.yml"
    cat > "$PROJECT_SPEC" << EOF
name: HeliumDive
options:
  bundleIdPrefix: app.heliumdive
  deploymentTarget:
    iOS: "17.0"
  xcodeVersion: "16.0"
  createIntermediateGroups: true
settings:
  base:
    SWIFT_VERSION: "5.10"
    TARGETED_DEVICE_FAMILY: "1"
    IPHONEOS_DEPLOYMENT_TARGET: "17.0"
    CODE_SIGNING_ALLOWED: "NO"
    CODE_SIGNING_REQUIRED: "NO"
    ENABLE_USER_SCRIPT_SANDBOXING: "NO"
    DEVELOPMENT_TEAM: ""
targets:
  HeliumDive:
    type: application
    platform: iOS
    sources:
      - path: ../HeliumDive
        excludes:
          - Info.plist
          - "*.entitlements"
      - path: ../Shared
      - path: ish_staged/iSH
      - path: ish_staged/Resources
        buildPhase: resources
    dependencies:
      - target: HeliumDiveWidgets
    settings:
      base:
        PRODUCT_BUNDLE_IDENTIFIER: app.heliumdive
        INFOPLIST_FILE: HeliumDive/Info.plist
        CODE_SIGN_ENTITLEMENTS: HeliumDive/HeliumDive.entitlements
        MARKETING_VERSION: "0.1.0"
        CURRENT_PROJECT_VERSION: "1"
        ARCHS: arm64
        EXCLUDED_ARCHS[sdk=iphonesimulator*]: x86_64
        SWIFT_OBJC_BRIDGING_HEADER: HeliumDive/ISHBridge/HeliumDive-Bridging-Header.h
        SWIFT_ACTIVE_COMPILATION_CONDITIONS: "\$(inherited) ISH_ARM64_LINKED"
        GCC_PREPROCESSOR_DEFINITIONS: "\$(inherited) ISH_ARM64_LINKED=1 ISH_INTERNAL=1 GUEST_ARM64=1"
        HEADER_SEARCH_PATHS: "\$(inherited) $ISH_SRC/deps/include $ISH_SRC/deps/include/ish $IOS_DIR/HeliumDive/ISHBridge $STAGED_DIR/iSH $STAGED_DIR/Diagnostics"
        LIBRARY_SEARCH_PATHS: "\$(inherited) $ISH_SRC/deps/libs"
        OTHER_LDFLAGS: "\$(inherited) -lish_emu -lish -lfakefs -lsqlite3 -lz -lresolv -Wl,-stack_size,0x1000000"
    scheme:
      testTargets: []
  HeliumDiveWidgets:
    type: app-extension
    platform: iOS
    sources:
      - path: ../HeliumDiveWidgets
        excludes:
          - Info.plist
          - "*.entitlements"
      - path: ../Shared
    settings:
      base:
        PRODUCT_BUNDLE_IDENTIFIER: app.heliumdive.widgets
        INFOPLIST_FILE: HeliumDiveWidgets/Info.plist
        CODE_SIGN_ENTITLEMENTS: HeliumDiveWidgets/HeliumDiveWidgets.entitlements
        MARKETING_VERSION: "0.1.0"
        CURRENT_PROJECT_VERSION: "1"
        ARCHS: arm64
        EXCLUDED_ARCHS[sdk=iphonesimulator*]: x86_64
        SKIP_INSTALL: YES
    scheme:
      testTargets: []
EOF

    export ISH_SWIFT_FLAGS="ISH_ARM64_LINKED"
    export ISH_OBJC_DEFS="ISH_ARM64_LINKED=1 ISH_INTERNAL=1 GUEST_ARM64=1"
    export ISH_INCLUDE_DIR="$ISH_SRC/deps/include $ISH_SRC/deps/include/ish $IOS_DIR/HeliumDive/ISHBridge $STAGED_DIR/iSH $STAGED_DIR/Diagnostics"
    export ISH_LIBS_DIR="$ISH_SRC/deps/libs"
    export ISH_LDFLAGS="-lish_emu -lish -lfakefs -lsqlite3 -lz -lresolv -Wl,-stack_size,0x1000000"
fi

echo ">>> Generating Xcode project with xcodegen ($PROJECT_SPEC)..."
xcodegen generate --spec "$PROJECT_SPEC" --project "$IOS_DIR"

echo ">>> Building unsigned Release app + Dynamic Island extension..."
xcodebuild \
    -project "$IOS_DIR/HeliumDive.xcodeproj" \
    -scheme HeliumDive \
    -configuration Release \
    -sdk iphoneos \
    -derivedDataPath "$BUILD_DIR/DerivedData" \
    ARCHS=arm64 \
    ONLY_ACTIVE_ARCH=NO \
    CODE_SIGNING_ALLOWED=NO \
    CODE_SIGNING_REQUIRED=NO \
    build

APP_PATH="$BUILD_DIR/DerivedData/Build/Products/Release-iphoneos/HeliumDive.app"
rm -rf "$BUILD_DIR/Payload" "$OUT_IPA"
mkdir -p "$BUILD_DIR/Payload"
cp -R "$APP_PATH" "$BUILD_DIR/Payload/"
(cd "$BUILD_DIR" && zip -qry "$OUT_IPA" Payload)

echo ">>> Built unsigned IPA: $OUT_IPA"
ls -lh "$OUT_IPA"
