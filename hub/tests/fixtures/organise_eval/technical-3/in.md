docker compose setup for the hub

services needed: hub, ollama, caddy
ports: hub 8767, ollama 11434
```yaml
services:
  hub:
    image: v4ult-hub:dev
    ports:
      - "8767:8767"
    volumes:
      - ./data:/data
```
gotcha: volume path must be absolute on windows
env vars
| name | default | what |
| HUB_TOKEN | none | api auth |
| HUB_MODEL | granite4.1:3b | labeller |
- [ ] write the healthcheck
- [x] pin the ollama image
