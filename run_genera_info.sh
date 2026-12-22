#!/bin/bash

# Forzar PATH mínimo
export PATH=/usr/bin:/bin

# Forzar IPv4 (por si acaso)
export GODEBUG=netdns=go
export REQUESTS_CA_BUNDLE=""

# Ir al proyecto
cd /home/mauricio/genera_info_baile || exit 1

# Activar venv
source venv/bin/activate

# Ejecutar script
python genera_informacion.py >> /home/mauricio/genera_info_baile/cron.log 2>&1
