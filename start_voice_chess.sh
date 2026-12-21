#!/bin/bash
# Start from the project directory so models, sprites, and engines are found.
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 1
cd -- "$project_dir" || exit 1

if [[ -x "$project_dir/venv/bin/python" ]]; then
    python_bin="$project_dir/venv/bin/python"
elif [[ -x "$project_dir/.venv/bin/python" ]]; then
    python_bin="$project_dir/.venv/bin/python"
else
    printf 'No Python virtual environment found in venv or .venv.\n' >&2
    exit 1
fi

case "${1:-}" in
    "") exec "$python_bin" "$project_dir/voice_chess_launcher.py" ;;
    --chess) program=main.py ;;
    --calibrate) program=motor_and_magnet.py ;;
    *) printf 'Usage: %s [--chess|--calibrate]\n' "$0" >&2; exit 2 ;;
esac
shift
if [[ "$program" == "main.py" ]]; then
    exec "$python_bin" -u "$project_dir/main.py" "$@"
fi
exec "$python_bin" -u "$project_dir/run_hardware_program.py" "$program" "$@"
