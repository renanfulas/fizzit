$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker não foi encontrado. Instale Docker Desktop com Docker Compose v2 e tente novamente."
}

docker info --format '{{.ServerVersion}}' *> $null
if ($LASTEXITCODE -ne 0) {
    throw "O Docker Engine não está em execução. Inicie o Docker Desktop e tente novamente."
}

if (-not (Test-Path ".env")) {
    # Não associe credenciais novas a um volume existente: o Postgres conserva a senha original,
    # então o .env gerado impediria a aplicação de se conectar.
    docker volume inspect "fizzit-chatwoot-dev_chatwoot_postgres" *> $null
    if ($LASTEXITCODE -eq 0) {
        throw "Volume PostgreSQL existente detectado sem .env. Restaure o .env usado por essa instalação antes de iniciar; não gere credenciais novas para um banco persistente."
    }

    $envText = Get-Content ".env.example" -Raw
    foreach ($name in @("SECRET_KEY_BASE", "POSTGRES_PASSWORD", "REDIS_PASSWORD")) {
        $bytes = New-Object byte[] 32
        $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try {
            $generator.GetBytes($bytes)
        }
        finally {
            $generator.Dispose()
        }
        $value = [System.BitConverter]::ToString($bytes).Replace("-", "").ToLowerInvariant()
        $envText = [regex]::Replace($envText, "(?m)^$name=.*$", "$name=$value")
    }
    [System.IO.File]::WriteAllText((Join-Path $PSScriptRoot ".env"), $envText, (New-Object System.Text.UTF8Encoding($false)))
}

$envValues = @{}
foreach ($line in Get-Content ".env") {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        $envValues[$matches[1]] = $matches[2].Trim()
    }
}
foreach ($name in @("SECRET_KEY_BASE", "POSTGRES_PASSWORD", "REDIS_PASSWORD")) {
    $value = $envValues[$name]
    $normalizedValue = $value
    if ($normalizedValue.Length -ge 2 -and
        ($normalizedValue[0] -eq '"' -or $normalizedValue[0] -eq "'") -and
        $normalizedValue[-1] -eq $normalizedValue[0]) {
        $normalizedValue = $normalizedValue.Substring(1, $normalizedValue.Length - 2).Trim()
    }
    if ([string]::IsNullOrWhiteSpace($normalizedValue) -or
        $normalizedValue.Length -lt 32 -or
        $normalizedValue -match '^(troque-aqui|change-me|changeme)$') {
        throw "A variável $name em .env deve ter pelo menos 32 caracteres e não pode usar placeholder. Gere outro .env ou substitua o valor manualmente."
    }
}

docker compose -f compose.yaml config --quiet
if ($LASTEXITCODE -ne 0) { throw "A configuração do Compose é inválida." }

docker compose -f compose.yaml run --rm rails bundle exec rails db:chatwoot_prepare
if ($LASTEXITCODE -ne 0) { throw "A preparação do banco falhou; consulte os logs com docker compose logs." }

docker compose -f compose.yaml up -d
if ($LASTEXITCODE -ne 0) { throw "Não foi possível iniciar o Chatwoot; consulte os logs com docker compose logs." }

Write-Host "Chatwoot iniciado em http://localhost:3000"
