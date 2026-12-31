ARG BUILD_FROM=ghcr.io/home-assistant/base:3.24
FROM ${BUILD_FROM}
RUN apk add --no-cache python3 py3-pip
WORKDIR /app
COPY gateway_agent.py device_integrations.py gateway_device_registry.py ./
RUN pip3 install --no-cache-dir --break-system-packages websockets==14.2
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD [ "/run.sh" ]
