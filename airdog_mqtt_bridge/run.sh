#!/usr/bin/with-contenv bashio

export AIRDOG_LOGIN=$(bashio::config 'airdog_login')
export AIRDOG_PASSWORD=$(bashio::config 'airdog_password')
export AIRDOG_REGION=$(bashio::config 'airdog_region')
export MQTT_HOST=$(bashio::config 'mqtt_host')
export MQTT_PORT=$(bashio::config 'mqtt_port')
export MQTT_USER=$(bashio::config 'mqtt_user')
export MQTT_PASSWORD=$(bashio::config 'mqtt_password')
export POLL_INTERVAL=$(bashio::config 'poll_interval')

bashio::log.info "Starting Airdog MQTT Bridge..."
exec python3 /app/airdog_bridge.py
