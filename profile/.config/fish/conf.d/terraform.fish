if not set -q TF_PLUGIN_CACHE_DIR
    set -gx TF_PLUGIN_CACHE_DIR "$HOME/.terraform.d/plugin-cache"
end
