Push-Location -LiteralPath $PSScriptRoot
try {
    uv sync
    if ($LASTEXITCODE -eq 0) {
        uv run streamlit run dashboard.py --server.address 127.0.0.1 @args
    }
} finally {
    Pop-Location
}
