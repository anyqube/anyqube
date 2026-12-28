/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Runs the qube's greeting on an inherited socket (fd 0), for the Python tests. */
#include "hello.h"
int main(void) { return say_hello(0, 4242) ? 1 : 0; }
