# fish's bundled cargo completion runs `cargo --list` on load. Through the lazy
# cargo shim, that installs Rust while you are still typing. Load it only once
# Rust is installed; until then cargo has no completions (new shells pick it up).
set -l rust_bins $MISE_DATA_DIR/installs/rust/*/bin
if path filter -q -d $rust_bins
    status get-file completions/cargo.fish | source
end
