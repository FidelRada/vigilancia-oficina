#!/usr/bin/env bash
# Corre pruebas del modulo en la base `condo_dist` ya instalada: odoo_test.sh "<test-tags>" (ver --test-tags de Odoo). Imprime solo lo relevante.
set -u
docker exec condo_ofi_odoo odoo -c /tmp/odoo.conf -d condo_dist -u condo_incidencias --stop-after-init --http-interface=127.0.0.1 --http-port=8070 --workers=0 \
  --max-cron-threads=0 --test-enable --test-tags "$1" 2>&1 | grep -E "Starting Test|ERROR|FAIL|Traceback|AssertionError|post-tests|failed, " | sed 's/^[0-9-]* [0-9:,]* [0-9]* //'
