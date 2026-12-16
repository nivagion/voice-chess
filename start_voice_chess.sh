#!/bin/bash
# Start from the project directory so models, sprites, and engines are found.
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 1
cd -- "$project_dir" || exit 1

case "${1:-}" in
    "") exec /usr/bin/python3 "$project_dir/voice_chess_launcher.py" ;;
    --chess) program=main.py ;;
    --calibrate) program="$project_dir/../motor_and_magnet.py" ;;
    *) printf 'Usage: %s [--chess|--calibrate]\n' "$0" >&2; exit 2 ;;
esac

if [[ -x "$project_dir/venv/bin/python" ]]; then
    python_bin="$project_dir/venv/bin/python"
elif [[ -x "$project_dir/.venv/bin/python" ]]; then
    python_bin="$project_dir/.venv/bin/python"
else
    printf 'No Python virtual environment found in venv or .venv.\n'
    read -r -p 'Press Enter to close this terminal. '
    exit 1
fi

"$python_bin" -u "$project_dir/run_hardware_program.py" "$program"
game_status=$?
if [[ "$game_status" -ne 0 ]]; then
    printf '\nProgram finished with exit code %s.\n' "$game_status"
    read -r -p 'Press Enter to return to the menu. '
fi
exit "$game_status"
