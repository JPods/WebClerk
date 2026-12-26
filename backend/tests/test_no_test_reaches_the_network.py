"""No test makes a network request (review of fix/w13, P5: nothing stopped one, and the suite once
passed only because a live WC_HQ answered). conftest.py refuses every connection that leaves this
machine and fails the test that tried. The addresses here are reserved ones that name no host.
"""
import socket

import pytest

import conftest


def test_a_connection_off_this_machine_is_refused_and_counted():
    with pytest.raises(conftest.NetworkRefused):
        socket.create_connection(('192.0.2.1', 9), timeout=0.2)             # TEST-NET-1 (RFC 5737)
    assert conftest.take_network_attempts() == ['192.0.2.1']


def test_a_name_is_not_looked_up_off_this_machine():
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo('zz-no-such-host.example.org', 443)
    assert conftest.take_network_attempts() == ['zz-no-such-host.example.org']


def test_a_reserved_name_resolves_to_nothing_and_is_no_attempt():
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo('partner.invalid', 443)
    assert conftest.take_network_attempts() == []


def test_this_machine_is_reached_as_before():
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen(1)
    try:
        socket.create_connection(listener.getsockname(), timeout=2).close()
    finally:
        listener.close()
    assert conftest.take_network_attempts() == []


def test_a_test_that_tried_is_failed_by_name():
    conftest._network_attempts.append('zz.example.org')
    with pytest.raises(AssertionError) as failed:
        conftest.fail_if_the_network_was_tried('tests/zz.py::test_zz')
    assert 'zz.example.org' in str(failed.value) and 'tests/zz.py::test_zz' in str(failed.value)
    assert conftest.take_network_attempts() == []
