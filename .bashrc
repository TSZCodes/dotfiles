#
# ~/.bashrc
#

export COLORTERM=truecolor

export DISPLAY=:0

# If not running interactively, don't do anything
[[ $- = *i* ]] && source /usr/share/blesh/ble.sh --noattach

# Add fzf, autocomplete
eval "$(zoxide init bash)"
source <(carapace _carapace)
eval "$(starship init bash)"

# Gonna be honest idk what these do
. "$HOME/.cargo/env"
export PATH=$PATH:/home/tsz/.spicetify

# Auto-Start
/usr/local/bin/autostart_terminal.sh

# Detect Aliases
if [ -f ~/.bash_aliases ]; then
  . ~/.bash_aliases
fi
shopt -s autocd

# Man (Aqsha) Pages
# export MANPAGER="sh -c 'col -bx | bat -l man -p'" # to use bat, i prefer nvim though
# export MANROFFOPT="-c"
export MANPAGER='nvim +Man!'

# BEGIN opam configuration
# This is useful if you're using opam as it adds:
#   - the correct directories to the PATH
#   - auto-completion for the opam binary
# This section can be safely removed at any time if needed.
test -r '/home/tsz/.opam/opam-init/init.sh' && . '/home/tsz/.opam/opam-init/init.sh' >/dev/null 2>/dev/null || true
# END opam configuration

[[ ${BLE_VERSION-} ]] && ble-attach
# Silently eat leaked Device Attribute queries from fast terminals like Ghostty
read -t 0.05 -n 100 -s </dev/tty || true
export PATH="$HOME/.local/bin:$PATH"

[ -f "/home/tsz/.ghcup/env" ] && . "/home/tsz/.ghcup/env" # ghcup-env