#!/usr/bin/env bash
set -euo pipefail

# Executa as migrações SQL no Supabase (`sa-east-1` - São Paulo).
# IMPORTANTE: Use a connection string DIRETA (porta 5432) para migrações DDL,
# e a string do Transaction Pooler (porta 6543) para a variável DATABASE_URL do app.

if [[ -z "${SUPABASE_DIRECT_DATABASE_URL:-}" ]]; then
  echo "Erro: defina SUPABASE_DIRECT_DATABASE_URL antes de rodar."
  echo "Exemplo:"
  echo "  export SUPABASE_DIRECT_DATABASE_URL='postgresql://postgres:<SENHA>@db.<REF>.supabase.co:5432/postgres?sslmode=require'"
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIGRATIONS_DIR="${SCRIPT_DIR}/../db/migrations"

echo "==> Aplicando 001_initial_schema.sql..."
psql "${SUPABASE_DIRECT_DATABASE_URL}" -v ON_ERROR_STOP=1 -f "${MIGRATIONS_DIR}/001_initial_schema.sql"

echo "==> Aplicando 003_prontto_multi_niche.sql (Multi-Tenant & 9 Nichos Prontto)..."
psql "${SUPABASE_DIRECT_DATABASE_URL}" -v ON_ERROR_STOP=1 -f "${MIGRATIONS_DIR}/003_prontto_multi_niche.sql"

if [[ "${SEED_CLINIC:-false}" == "true" ]]; then
  echo "==> Aplicando 002_seed_clinic.sql (seed inicial de serviços)..."
  psql "${SUPABASE_DIRECT_DATABASE_URL}" -v ON_ERROR_STOP=1 -f "${MIGRATIONS_DIR}/002_seed_clinic.sql"
fi

echo "==> Migrações concluídas com sucesso!"
