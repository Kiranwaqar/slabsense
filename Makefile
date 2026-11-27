# Shortcuts. On Windows without make, run the command on the right directly.

up:        ## docker compose up -d
	docker compose up -d

down:      ## docker compose down
	docker compose down

test:      ## pytest
	pytest
