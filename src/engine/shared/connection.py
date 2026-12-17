"""Nonblocking detection of disconnected HTTP audio clients."""
import select
import socket

def peer_closed(connection):
    try:
        readable,_,_=select.select([connection],[],[],0)
        return bool(readable) and connection.recv(1,socket.MSG_PEEK)==b''
    except OSError:return True
