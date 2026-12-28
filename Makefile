# SPDX-License-Identifier: GPL-2.0-or-later
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
B := build

# help is the first target, so plain `make` shows this list instead of running
# the tests. This is the default on purpose; run `make test` to test.
.PHONY: help test test-vm clean
help: ## Show this list of targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/^([a-z-]+):.*## /\1\t/'
test: $(B)/unit_hello $(B)/unix_client ## Build and run the unit tests
	$(B)/unit_hello
	python3 -m unittest discover -s tests/unit -v
	for f in tests/vsock/run.sh scripts/*.sh; do bash -n $$f || exit 1; done

test-vm: $(B)/init ## Run the vsock test in a VM (needs KVM)
	tests/vsock/run.sh

$(B):
	mkdir -p $@
$(B)/unit_hello: tests/unit/unit_hello.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -Itests/vsock $< -o $@
$(B)/unix_client: tests/unit/unix_client.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -Itests/vsock $< -o $@
$(B)/init: tests/vsock/init.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -static $< -o $@
clean: ## Remove build output
	rm -rf $(B)
