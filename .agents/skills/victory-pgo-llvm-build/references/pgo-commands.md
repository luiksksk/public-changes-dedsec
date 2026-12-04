# Windows PowerShell 5.1 Commands for Stage 2 LLVM PGO

Replace `<VICTORY_SRC>` and `<LAB_ROOT>` with your local paths. Keep
`--jobs 2` on 8 GB RAM machines to prevent linker OOM.

## 1. Verify Matching `rustc` and `llvm-profdata.exe`

```powershell
rustc +stable --version --verbose
$sysroot = (rustc +stable --print sysroot).Trim()
$profdata = Get-ChildItem "$sysroot\lib\rustlib" -Recurse -Filter "llvm-profdata.exe" | Select-Object -First 1 -ExpandProperty FullName
Write-Output "LLVM_PROFDATA=$profdata"
```

## 2. Temporary Stage 1 Flush Thread (`apps/victory/src/main.rs`)

Add at the start of `main()` **for Stage 1 only** (and `git checkout` BEFORE Stage 2):

```rust
// TEMPORARY Stage 1 PGO periodic flush — REVERT BEFORE STAGE 2!
{
    unsafe extern "C" {
        fn __llvm_profile_write_file() -> i32;
    }
    let _ = std::thread::Builder::new()
        .name("pgo-flush".into())
        .spawn(|| loop {
            std::thread::sleep(std::time::Duration::from_secs(20));
            unsafe { __llvm_profile_write_file(); }
        });
}
```

## 3. Build Stage 1 (Instrumented)

```powershell
$env:CARGO_TARGET_DIR = "<LAB_ROOT>\target-pgo"
$env:RUSTFLAGS = "-C target-cpu=x86-64-v3 -C profile-generate=<LAB_ROOT>\pgo-data"
New-Item -ItemType Directory -Force "<LAB_ROOT>\pgo-data" | Out-Null
cargo +stable build --manifest-path "<VICTORY_SRC>\Cargo.toml" --profile turbo -p victory --jobs 2
```

## 4. Merge & Verify Real Gameplay Counts (Mandatory Gate)

After running Stage 1 on Open World (`world.profraw`) and Prison (`prison.profraw`):

```powershell
Get-Item "<LAB_ROOT>\pgo-data\*.profraw" | Select-Object Name, @{n='MB';e={[math]::Round($_.Length/1MB,2)}}
& $profdata merge -o "<LAB_ROOT>\pgo-data\merged.profdata" `
    "<LAB_ROOT>\pgo-data\world.profraw" `
    "<LAB_ROOT>\pgo-data\prison.profraw"
& $profdata show --topn=20 "<LAB_ROOT>\pgo-data\merged.profdata"
```

Expected sanity check:
- Each `.profraw` is `~100 MB` (NOT `0 B` or `< 1 MB`).
- `Total functions` is `~40,000+` and `Maximum function count` is in the **billions**.
- Top functions are real VIctory runtime hotpaths (`texture::digest`, `dstorage::is_complete`, `shadow::find_buffer`, `dsp::Convolver`, etc.), NOT `build_script_build`.

## 5. Revert Temp Flush & Build Stage 2

```powershell
git -C "<VICTORY_SRC>" checkout -- apps/victory/src/main.rs
git -C "<VICTORY_SRC>" status -sb

$env:CARGO_TARGET_DIR = "<LAB_ROOT>\target-pgo"
$env:RUSTFLAGS = "-C target-cpu=x86-64-v3 -C profile-use=<LAB_ROOT>\pgo-data\merged.profdata -C llvm-args=-pgo-warn-missing-function=false"
cargo +stable build --manifest-path "<VICTORY_SRC>\Cargo.toml" --profile turbo -p victory --jobs 2
```

Verify **0 PGO format warnings** in the compiler output, copy
`<LAB_ROOT>\target-pgo\turbo\victory.exe` to staging, and hash it:

```powershell
Get-FileHash "<LAB_ROOT>\target-pgo\turbo\victory.exe" -Algorithm SHA256
```

## 6. Post-Promotion Cleanup

```powershell
Remove-Item -Recurse -Force "<LAB_ROOT>\target-pgo", "<LAB_ROOT>\pgo-data"
```
