# SPDX-License-Identifier: GPL-2.0-or-later
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
B := build
QDB := $(B)/qubesdb/src
# What "make" builds for real qubes. No test puts its own programs there.
PROGRAMS := $(B)/programs
# A directory that keeps the downloaded packages for the next run. Without it, none is kept.
PACKAGES ?=
# The parts of test-runner-fedora. CI spreads them over its jobs.
FEDORA_TESTS ?= terminal network qrexec xorg windows fedora anyqube xterm hangs messages

.PHONY: all test test-vm test-memory test-qubesdb test-qrexec test-template test-runner-fedora test-passt test-windows test-runner-windows runner-parts video clean
VCHAN_SRC := $(addprefix vchan-vsock/,init.c io.c ring.c socket.c)
VCHAN_HDR := $(wildcard vchan-vsock/*.h)

# Everything that a Fedora qube needs.
all: $(B)/packages-checked $(B)/template/done $(PROGRAMS)/initrd

test: $(B)/unit_hello $(B)/unix_client $(B)/unit_vchan $(B)/vchan_host $(B)/unit_memory $(B)/unit_xengnttab
	$(B)/unit_hello
	$(B)/unit_vchan
	$(B)/unit_memory
	$(B)/unit_xengnttab
	python3 -m unittest discover -s tests/unit -v
	for f in tests/vsock/*.sh tests/disks/run.sh tests/memory/run.sh tests/qubesdb/*.sh tests/qrexec/*.sh runner/*.sh tests/runner/*.sh tests/runner/network-files/etc/*.sh tests/passt/run.sh tests/windows/*.sh scripts/*.sh template/*.sh $$(find template/files -name "*.sh") tests/template/*.sh tests/template/files/etc/*.sh; do bash -n $$f || exit 1; done

runner-parts: $(B)/init $(B)/vchan_host $(B)/libvchan.so
	tests/vsock/run.sh # it leaves the kernel and the drivers
	SYSTEMD=1 tests/qubesdb/build.sh # the runner needs a daemon that stays its child
	$(CC) $(CFLAGS) -Itests/vsock -I$(QDB)/include tests/runner/guest.c \
		-L$(QDB)/client -lqubesdb -o $(B)/runner_test

test-vm: runner-parts $(B)/template_init $(B)/disks_load
	tests/runner/run.sh
	HOST_ONLY=1 tests/qrexec/build.sh # the runner starts qrexec-daemon for a VM with disks
	tests/runner/run.sh disks
	tests/runner/run.sh full
	tests/disks/run.sh

test-memory: $(B)/memory.cpio # nothing may run beside it, so test-vm does not start it
	tests/memory/run.sh

test-qubesdb: $(B)/libvchan.so $(B)/standin.so
	tests/qubesdb/build.sh
	tests/qubesdb/run.sh

test-qrexec: $(B)/libvchan.so $(B)/qrexec_adapter.so $(B)/standin.so
	tests/qrexec/build.sh
	tests/qrexec/run.sh

test-template: $(B)/template_init $(B)/libvchan.so $(B)/libxengnttab.so
	tests/template/refuse.sh
	tests/template/run.sh $(PACKAGES)

test-runner-fedora:
	python3 tests/runner/make.py # runs "make" in a terminal
	tests/qubesdb/build.sh # like test-qubesdb. The qubes must still start with what "make" built
	$(if $(filter xterm,$(FEDORA_TESTS)),tests/windows/build.sh)
	for test in $(FEDORA_TESTS); do tests/runner/run.sh $$test || exit 1; done
	template/fetch.sh # checks that the template is unmodified

test-windows: $(B)/libvchan.so $(B)/standin.so
	tests/windows/build.sh
	tests/windows/run.sh
	tests/windows/run.sh attacks

test-runner-windows: runner-parts $(B)/window
	HOST_ONLY=1 tests/qrexec/build.sh
	tests/windows/build.sh
	rm -rf $(B)/window-initramfs
	mkdir -p $(B)/window-initramfs/bin
	cp $(B)/window $(B)/window-initramfs/bin/
	tests/vsock/modules.sh "$${GUEST_KVER:-$$(uname -r)}" $(B)/window-initramfs/modules \
		virtio_pci vmw_vsock_virtio_transport virtio_blk ext4 button evdev \
		nfit nd_pmem device_dax dax_pmem
	cd $(B)/window-initramfs && find . | cpio -o -H newc --quiet > ../window-initramfs.cpio
	tests/runner/run.sh guid

test-passt:
	tests/passt/run.sh

# Records the video of README.md anew. Not needed to use Anyqube: see DEVELOPMENT.md.
video:
	video/record.py

$(B):
	mkdir -p $@
# First of all, so that a missing package gives a message that helps, and nothing is downloaded
# before. Also with -j. The tests need fewer packages, so they do not check these.
$(B)/packages-checked: runner/packages.py | $(B)
	runner/packages.py
	touch $@
ifeq ($(filter-out all,$(MAKECMDGOALS)),)
$(B)/template/done $(PROGRAMS)/done $(PROGRAMS)/initrd $(B)/libvchan.so $(B)/libxengnttab.so $(B)/template_init: | $(B)/packages-checked
endif
# These files are in the directories that they stand for, so they are gone when those are.
$(B)/template/done: $(addprefix template/,fetch.sh modules.sh verify.sh unpacked.sha256) $(wildcard template/keys/*)
	$(if $(PACKAGES),mkdir -p $(PACKAGES))
	template/fetch.sh $(B)/template $(PACKAGES)
	touch $@
# In a new directory, because a running qube still uses the files of the old one. Makefile: an update
# can add a program here, and a checkout that was built before must get it.
$(PROGRAMS)/done: Makefile tests/qubesdb/build.sh tests/qrexec/build.sh tests/windows/build.sh $(wildcard patches/*/*) $(B)/libvchan.so
	SYSTEMD=1 tests/qubesdb/build.sh
	HOST_ONLY=1 tests/qrexec/build.sh
	tests/windows/build.sh
	rm -rf $(PROGRAMS).new
	mkdir $(PROGRAMS).new
	cp $(B)/libvchan.so $(QDB)/daemon/qubesdb-daemon $(QDB)/client/qubesdb-cmd $(QDB)/client/libqubesdb.so \
		$(addprefix $(B)/qrexec/src/,daemon/qrexec-daemon daemon/qrexec-client libqrexec/libqrexec-utils.so.*[0-9]) \
		$(addprefix $(B)/windows/,qubes-guid libqubes-pure.so.0) \
		$(PROGRAMS).new
	touch $(PROGRAMS).new/done
	rm -rf $(PROGRAMS)
	mv $(PROGRAMS).new $(PROGRAMS)
$(PROGRAMS)/initrd: $(PROGRAMS)/done $(B)/template/done template/initramfs.sh $(B)/template_init $(B)/libxengnttab.so $(shell find template/files)
	template/initramfs.sh $@.new
	mv $@.new $@
$(B)/unit_hello: tests/unit/unit_hello.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -Itests/vsock $< -o $@
$(B)/unix_client: tests/unit/unix_client.c tests/vsock/hello.h | $(B)
	$(CC) $(CFLAGS) -Itests/vsock $< -o $@
$(B)/unit_vchan: tests/unit/unit_vchan.c $(VCHAN_SRC) $(VCHAN_HDR) | $(B)
	$(CC) $(CFLAGS) -pthread -Ivchan-vsock tests/unit/unit_vchan.c $(VCHAN_SRC) -o $@
$(B)/unit_memory: tests/unit/unit_memory.c tests/memory/pattern.h | $(B)
	$(CC) $(CFLAGS) -Itests/memory $< -o $@
$(B)/unit_xengnttab: tests/unit/unit_xengnttab.c template/xengnttab.c | $(B)
	$(CC) $(CFLAGS) -D_GNU_SOURCE $< -o $@
$(B)/memory.cpio: tests/memory/speed.c tests/memory/pattern.h $(B)/init
	rm -rf $(B)/memory-initramfs
	mkdir -p $(B)/memory-initramfs
	cp $(B)/init $(B)/memory-initramfs/init
	$(CC) $(CFLAGS) -static tests/memory/speed.c -o $(B)/memory-initramfs/runner_test
	cd $(B)/memory-initramfs && find . | cpio -o -H newc --quiet > ../memory.cpio
$(B)/init: tests/vsock/init.c tests/vsock/hello.h tests/vsock/bulk.h $(VCHAN_SRC) $(VCHAN_HDR) | $(B)
	$(CC) $(CFLAGS) -static -pthread -Itests/vsock -Ivchan-vsock tests/vsock/init.c $(VCHAN_SRC) -o $@
$(B)/window: tests/runner/window.c $(VCHAN_SRC) $(VCHAN_HDR) | $(B)
	$(CC) $(CFLAGS) -static -pthread -Ivchan-vsock tests/runner/window.c $(VCHAN_SRC) -o $@
$(B)/vchan_host: tests/vsock/vchan_host.c tests/vsock/bulk.h $(VCHAN_SRC) $(VCHAN_HDR) | $(B)
	$(CC) $(CFLAGS) -pthread -Itests/vsock -Ivchan-vsock tests/vsock/vchan_host.c $(VCHAN_SRC) -o $@
$(B)/libvchan.so: $(VCHAN_SRC) $(VCHAN_HDR) | $(B)
	$(CC) $(CFLAGS) -fPIC -shared -pthread -Wl,-soname,libvchan.so $(VCHAN_SRC) -o $@
$(B)/libxengnttab.so: template/xengnttab.c template/xengnttab.map | $(B)
	$(CC) $(CFLAGS) -D_GNU_SOURCE -fPIC -shared -Wl,-soname,libxengnttab.so.1 \
		-Wl,--version-script,template/xengnttab.map $< -o $@
$(B)/standin.so: tests/qubesdb/standin.c $(VCHAN_HDR) $(B)/libvchan.so | $(B)
	$(CC) $(CFLAGS) -fPIC -shared -Ivchan-vsock $< -L$(B) -lvchan -o $@
$(B)/qrexec_adapter.so: tests/qrexec/adapter.c $(VCHAN_HDR) $(B)/libvchan.so | $(B)
	$(CC) $(CFLAGS) -fPIC -shared -Ivchan-vsock $< -L$(B) -lvchan -o $@
$(B)/template_init: template/init.c | $(B)
	$(CC) $(CFLAGS) -D_GNU_SOURCE -static $< -o $@
$(B)/disks_load: tests/disks/load.c | $(B)
	$(CC) $(CFLAGS) -static $< -o $@
clean:
	rm -rf $(B)
