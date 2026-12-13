#!/usr/bin/with-contenv bashio
set -e

bashio::log.info "---------------------------------------------------------------------------"
bashio::log.info "Starting scheiber CAN 2 MQTT Bridge..."

# Read config values using bashio
CAN_IFACE=$(bashio::config 'can_interface')
MQTT_HOST=$(bashio::config 'mqtt_host')
MQTT_PORT=$(bashio::config 'mqtt_port')
MQTT_USER=$(bashio::config 'mqtt_user')
MQTT_PASSWORD=$(bashio::config 'mqtt_password')
MQTT_TOPIC_PREFIX=$(bashio::config 'mqtt_topic_prefix')
LOG_LEVEL=$(bashio::config 'log_level')
DATA_DIR=$(bashio::config 'data_dir')
CONFIG_FILE=$(bashio::config 'config_file')
WEB_UI_ENABLED=$(bashio::config 'web_ui_enabled')
MCP_SERVER_ENABLED=$(bashio::config 'mcp_server_enabled')
# Absent in an options file from before 7.7.0: on by default.
POLL_STATE_ON_START=$(bashio::config 'poll_state_on_start' 'true')
# Off unless set: reading a module's configuration is opt-in (setup UI only).
ALLOW_CONFIGURATION_READ=$(bashio::config 'allow_configuration_read' 'false')
POLL_STATE_ARG="--poll-state-on-start"
if [ "${POLL_STATE_ON_START}" = "false" ]; then
    POLL_STATE_ARG="--no-poll-state-on-start"
fi

bashio::log.info "---------------------------------------------------------------------------"
bashio::log.info "Configuration Values:"
bashio::log.info "Using CAN interface: ${CAN_IFACE}"
bashio::log.info "MQTT user: ${MQTT_USER}"
bashio::log.info "MQTT host: ${MQTT_HOST}:${MQTT_PORT}"
bashio::log.info "MQTT topic prefix: ${MQTT_TOPIC_PREFIX}"
bashio::log.info "Log level: ${LOG_LEVEL}"
bashio::log.info "Data directory: ${DATA_DIR}"   
bashio::log.info "Configuration File: ${CONFIG_FILE}"
bashio::log.info "Web UI enabled: ${WEB_UI_ENABLED}"
bashio::log.info "MCP server enabled: ${MCP_SERVER_ENABLED}"
bashio::log.info "Poll state on start: ${POLL_STATE_ON_START}"
bashio::log.info "Allow configuration read: ${ALLOW_CONFIGURATION_READ}"

if [ "${WEB_UI_ENABLED}" = "true" ] || [ "${MCP_SERVER_ENABLED}" = "true" ]; then
    bashio::log.info "Management server will bind to 0.0.0.0"
fi

if [ "${MCP_SERVER_ENABLED}" = "true" ]; then
    bashio::log.warning "MCP server enabled: configuration editing and live CAN inspection are exposed; enable this only temporarily for setup or reverse engineering"
fi

if [ "${WEB_UI_ENABLED}" != "true" ] && [ "${MCP_SERVER_ENABLED}" = "true" ]; then
    bashio::log.warning "MCP server requested but web UI is disabled; skipping the management server"
fi

# Export variables for use in the python script
export CAN_INTERFACE="${CAN_IFACE}"
export MQTT_HOST="${MQTT_HOST}"
export MQTT_PORT="${MQTT_PORT}"
export MQTT_TOPIC_PREFIX="${MQTT_TOPIC_PREFIX}"
export MQTT_USER="${MQTT_USER}"
export MQTT_PASSWORD="${MQTT_PASSWORD}"
export LOG_LEVEL="${LOG_LEVEL}"
export LOG_LEVEL="${LOG_LEVEL}"
export DATA_DIR="${DATA_DIR}"
export CONFIG_FILE="${CONFIG_FILE}"

bashio::log.info "---------------------------------------------------------------------------"
bashio::log.info "Setting up CAN interface ${CAN_IFACE}..."
## Setup
# Configure only the configured interface. Other CAN interfaces on the host
# belong to other add-ons (e.g. an NMEA 2000 gateway on can0): touching them
# bounces their link, and a fault on one of them must not stop this bridge.
if ! ip link show "${CAN_IFACE}" > /dev/null 2>&1; then
    bashio::exit.nok "CAN interface ${CAN_IFACE} does not exist on the host"
fi

ip link set "${CAN_IFACE}" down 2>/dev/null || true
ip link set "${CAN_IFACE}" type can bitrate 250000 fd off restart-ms 100
if ! ip link set "${CAN_IFACE}" up; then
    bashio::exit.nok "Could not bring up CAN interface ${CAN_IFACE}; check the host kernel log for its CAN controller"
fi
ifconfig "${CAN_IFACE}" txqueuelen 10000

bashio::log.info "---------------------------------------------------------------------------"
bashio::log.info "Running migrations..."
# Run migration scripts if they exist
cd /src
source .venv/bin/activate

if [ -d "migrate" ]; then
    # Create migration tracker file if it doesn't exist
    MIGRATION_TRACKER="${DATA_DIR}/.migrations_applied"
    touch "${MIGRATION_TRACKER}"
    
    # Find all migration scripts (sorted by filename)
    for migration in $(find migrate -type f \( -name "*.sh" -o -name "*.py" \) | sort); do
        migration_name=$(basename "$migration")
        
        # Check if migration has already been applied
        if grep -Fxq "${migration_name}" "${MIGRATION_TRACKER}"; then
            bashio::log.debug "Migration ${migration_name} already applied, skipping"
            continue
        fi
        
        bashio::log.info "Running migration: ${migration_name}"
        
        # Run migration based on file type
        if [[ "$migration" == *.py ]]; then
            # Python migration (with venv already activated)
            if python3 "$migration" --data-dir "${DATA_DIR}" --config-file "${CONFIG_FILE}"; then
                echo "${migration_name}" >> "${MIGRATION_TRACKER}"
                bashio::log.info "Migration ${migration_name} completed successfully"
            else
                bashio::log.error "Migration ${migration_name} failed!"
                exit 1
            fi
        elif [[ "$migration" == *.sh ]]; then
            # Shell migration
            if bash "$migration" "${DATA_DIR}" "${CONFIG_FILE}"; then
                echo "${migration_name}" >> "${MIGRATION_TRACKER}"
                bashio::log.info "Migration ${migration_name} completed successfully"
            else
                bashio::log.error "Migration ${migration_name} failed!"
                exit 1
            fi
        fi
    done
fi

bashio::log.info "---------------------------------------------------------------------------"
bashio::log.info "Starting actual bridge..."

if [ "${WEB_UI_ENABLED}" = "true" ]; then
    bashio::log.info "Running Scheiber management server"
    CMD=(
        python3 -m scheiber_web
        --can-interface "${CAN_INTERFACE}"
        --mqtt-host "${MQTT_HOST}"
        --mqtt-port "${MQTT_PORT}"
        --mqtt-user "${MQTT_USER}"
        --mqtt-password "${MQTT_PASSWORD}"
        --mqtt-topic-prefix "${MQTT_TOPIC_PREFIX}"
        --log-level "${LOG_LEVEL}"
        --config "${CONFIG_FILE}"
        --data-dir "${DATA_DIR}"
        --port 8099
        "${POLL_STATE_ARG}"
    )
    if [ "${MCP_SERVER_ENABLED}" = "true" ]; then
        CMD+=(--enable-mcp-server)
    fi
    if [ "${ALLOW_CONFIGURATION_READ}" = "true" ]; then
        CMD+=(--allow-configuration-read)
    fi
    exec "${CMD[@]}"
fi

bashio::log.info "Web UI disabled; running CAN MQTT bridge only"
exec python3 -m can_mqtt_bridge \
     --can-interface "${CAN_INTERFACE}" \
     --mqtt-host "${MQTT_HOST}" \
     --mqtt-port "${MQTT_PORT}" \
     --mqtt-user "${MQTT_USER}" \
     --mqtt-password "${MQTT_PASSWORD}" \
     --mqtt-topic-prefix "${MQTT_TOPIC_PREFIX}" \
     --log-level "${LOG_LEVEL}" \
     --config "${CONFIG_FILE}" \
     --data-dir "${DATA_DIR}" \
     "${POLL_STATE_ARG}"
