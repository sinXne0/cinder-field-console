#!/bin/sh
# DarkSecLabz terminal takeover. Authorized use only.
clear
printf '\033[?25l'
printf '\033[1;35m=====================================================\033[0m\n'
printf '\033[1;36m%s\033[0m\n' '    ____  ___    ____  __ _______ ______________    ___    ____ _____'
printf '\033[1;36m%s\033[0m\n' '   / __ \/   |  / __ \/ //_/ ___// ____/ ____/ /   /   |  / __ )__  /'
printf '\033[1;36m%s\033[0m\n' '  / / / / /| | / /_/ / ,<  \__ \/ __/ / /   / /   / /| | / __  | / /'
printf '\033[1;36m%s\033[0m\n' ' / /_/ / ___ |/ _, _/ /| |___/ / /___/ /___/ /___/ ___ |/ /_/ / / /__'
printf '\033[1;36m%s\033[0m\n' '/_____/_/  |_/_/ |_/_/ |_/____/_____/\____/_____/_/  |_/_____/ /____/'
printf '\033[1;35m=====================================================\033[0m\n'
printf '\033[1;5;33m        W E L C O M E   T O   D A R K S E C L A B Z        \033[0m'; sleep 0.25
printf '\r\033[2K\033[1;5;35m        W E L C O M E   T O   D A R K S E C L A B Z        \033[0m'; sleep 0.25
printf '\r\033[2K\033[1;5;33m        W E L C O M E   T O   D A R K S E C L A B Z        \033[0m\n'
printf '\033[1;31m[!]\033[0m authorized access only\n'
printf '\033[1;36m[*]\033[0m loading dark modules'; sleep 0.25
printf ' .'; sleep 0.25; printf ' .'; sleep 0.25; printf ' .\n'
printf '\033[1;32m[+]\033[0m host   : %s\n' "$(hostname)"
printf '\033[1;32m[+]\033[0m user   : %s\n' "$(whoami)"
printf '\033[1;32m[+]\033[0m kernel : %s\n' "$(uname -sr)"
printf '\033[1;32m[+]\033[0m time   : %s\n' "$(date)"
printf '\033[1;5;35m           D A R K S E C L A B Z   O N L I N E           \033[0m\n'
printf '\033[?25h'
stty echo < /dev/tty
