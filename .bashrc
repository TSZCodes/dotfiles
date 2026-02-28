#
# ~/.bashrc
#


# If not running interactively, don't do anything
[[ $- == *i* ]] && source /usr/share/blesh/ble.sh

alias ls='ls --color=auto'
alias grep='grep --color=auto'
. "$HOME/.cargo/env"

export PATH=$PATH:/home/tsz/.spicetify
eval "$(zoxide init bash)"
source <(carapace _carapace)
eval "$(starship init bash)"
alias config='/usr/bin/git --git-dir=/home/tsz/.dotfiles.git/ --work-tree=/home/tsz'
