#!/bin/sh
# 최초 기동 시 1회 실행: 대시보드 전용 읽기 계정과 테스트 DB 생성
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE ROLE dashboard_ro LOGIN PASSWORD '${DASHBOARD_RO_PASSWORD}';
GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO dashboard_ro;
GRANT USAGE ON SCHEMA public TO dashboard_ro;
CREATE DATABASE sentinel_test OWNER ${POSTGRES_USER};
SQL
