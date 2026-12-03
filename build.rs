use std::path::{Path, PathBuf};

fn main() {
    // This fork builds Android in CI only (see .github/workflows/build-apk.yml).
    // Shaders ship precompiled in src/vulkan/shaders/spv (regenerate them with
    // tools/spv-precompiler), so the `shaderc` build-dependency was dropped: its
    // vendored glslang/spirv-tools no longer compiles with modern toolchains
    // (SpvBuilder.h misses <cstdint> under GCC 13+, and CMake 4 rejects its
    // cmake_minimum_required < 3.5), and it cost ~10 minutes per build.
    copy_prebuilt_spirv();
}

/// Android builds embed precompiled SPIR-V (see tools/spv-precompiler) so that
/// Google shaderc never needs to be cross-compiled.
fn copy_prebuilt_spirv() {
    let shader_dir = Path::new("src/vulkan/shaders");
    let out_dir = PathBuf::from(std::env::var("OUT_DIR").expect("OUT_DIR is set by Cargo"));
    let spv_dir = shader_dir.join("spv");
    let shaders = [
        "world.vert.spv",
        "world.frag.spv",
        "gui.vert.spv",
        "gui.frag.spv",
        "panorama.vert.spv",
        "panorama.frag.spv",
        "panorama_blur.frag.spv",
    ];
    for file in shaders {
        let source = spv_dir.join(file);
        let target = out_dir.join(file);
        std::fs::copy(&source, &target).unwrap_or_else(|e| {
            panic!(
                "failed copying {} to {}: {e}",
                source.display(),
                target.display()
            )
        });
        println!("cargo:rerun-if-changed={}", source.display());
    }
}
