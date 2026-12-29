# SPDX-License-Identifier: GPL-2.0-or-later
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
B := build

.PHONY: test test-vm clean
VCHAN_SRC := $(addprefix vchan-vsock/,init.c io.c ring.c socket.c)
VCHAN_HDR := $(wildcard vchan-vsock/*.h)

test: $(B)/unit_hello $(B)/unix_client $(B)/unit_vchan $(B)/vchan_host
	$(B)/unit_hello
	$(B)/unit_vchan
	python3 -m unittest discover -s tests/unit -v
	for f in tests/vsock/run.sh scripts/*.sh; do bash -n $$f || exit 1; done

test-vm: $(B)/init $(B)/vchan_host
	tests/vsock/run.sh

$(B):
	mkdir -p $@
$(B)/unit_hello: tests/unit/unit_hello.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -Itests/vsock $< -o $@
$(B)/unix_client: tests/unit/unix_client.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -Itests/vsock $< -o $@
$(B)/unit_vchan: tests/unit/unit_vchan.c $(VCHAN_SRC) $(VCHAN_HDR) | $(B)
	$(CC) $(CFLAGS) -pthread -Ivchan-vsock tests/unit/unit_vchan.c $(VCHAN_SRC) -o $@
$(B)/init: tests/vsock/init.c tests/vsock/hello.h tests/vsock/bulk.h $(VCHAN_SRC) $(VCHAN_HDR) | $(B)
	$(CC) $(CFLAGS) -static -pthread -Itests/vsock -Ivchan-vsock tests/vsock/init.c $(VCHAN_SRC) -o $@
$(B)/vchan_host: tests/vsock/vchan_host.c tests/vsock/bulk.h $(VCHAN_SRC) $(VCHAN_HDR) | $(B)
	$(CC) $(CFLAGS) -pthread -Itests/vsock -Ivchan-vsock tests/vsock/vchan_host.c $(VCHAN_SRC) -o $@
clean:
	rm -rf $(B)
