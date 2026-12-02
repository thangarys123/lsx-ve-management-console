# Dev only: two fake LSX-VE hosts and the console API on http://127.0.0.1:8444 (serves web/dist).
$root = Split-Path -Parent $PSScriptRoot
Start-Process -NoNewWindow python -ArgumentList "$root/tests/fake_host.py", "9001", "esx-a", "12"
Start-Process -NoNewWindow python -ArgumentList "$root/tests/fake_host.py", "9002", "esx-b", "6"
$env:LSXMC_DEV = "1"; $env:LSXMC_DEV_PLAIN_HOSTS = "1"; $env:LSXMC_DEV_ADMIN_PASSWORD = "Dev-Passw0rd!"
Set-Location "$root/src"
python -m lsxmc.api.app
