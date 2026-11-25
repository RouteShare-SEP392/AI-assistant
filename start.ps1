$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$envFile = Join-Path $PSScriptRoot '.env'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Chưa có .venv. Chạy python -m venv .venv rồi cài requirements.txt.'
}
if (-not (Test-Path -LiteralPath $envFile -PathType Leaf)) {
    throw 'Chưa có .env. Sao chép .env.example và điền ASSISTANT_INTERNAL_SECRET.'
}

& $python -m uvicorn assistant_api:app --app-dir $PSScriptRoot --env-file $envFile --host 127.0.0.1 --port 8100
exit $LASTEXITCODE
