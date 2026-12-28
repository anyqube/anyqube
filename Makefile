# SPDX-License-Identifier: GPL-2.0-or-later
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
B := build

.PHONY: test test-vm clean
test: $(B)/unit_hello $(B)/unix_client
	$(B)/unit_hello
	python3 -m unittest discover -s tests/unit -v
	for f in tests/vsock/run.sh scripts/*.sh; do bash -n $$f || exit 1; done

test-vm: $(B)/init
	tests/vsock/run.sh

$(B):
	mkdir -p $@
$(B)/unit_hello: tests/unit/unit_hello.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -Itests/vsock $< -o $@
$(B)/unix_client: tests/unit/unix_client.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -Itests/vsock $< -o $@
$(B)/init: tests/vsock/init.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -static $< -o $@
clean:
	rm -rf $(B)
