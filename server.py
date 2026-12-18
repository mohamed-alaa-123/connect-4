"""
Connect 4 - Server (rooms + chat + persistent scoreboard)
Usage: python server.py [host] [port]

Protocol: TCP, newline-delimited JSON messages.

Client -> Server
  hello {name}            first message, registers the player
  create_room {name?}     create a room and sit in it
  join_room {room}        join a room by id
  leave_room              go back to the lobby
  move {col}              play a column (0..6)
  restart                 vote for a rematch
  chat {text}             chat (room chat if in a room, lobby chat otherwise)

Server -> Client
  hello_ok {name}         final (unique) name
  lobby {rooms, scores}   room list + top scores (sent to players in the lobby)
  joined {room, room_name, player}
  players {names}         names of the two seats in the room
  waiting / state / win / draw / restart_wait
  opponent_left {forfeit} / left / chat {from, text, scope} / error {msg}
"""
import json
import os
import socket
import sys
import threading

ROWS, COLS = 6, 7
DIRS = [(0, 1), (1, 0), (1, 1), (1, -1)]
SCORE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scores.json")
MAX_ROOMS = 30


class Client:
    def __init__(self, conn, addr):
        self.conn, self.addr = conn, addr
        self.name = None
        self.room = None
        self.pid = 0

    def send(self, msg):
        try:
            self.conn.sendall((json.dumps(msg) + "\n").encode())
        except OSError:
            pass


class Room:
    def __init__(self, rid, name):
        self.id, self.name = rid, name
        self.players = {}      # 1/2 -> Client
        self.starter = 1
        self.reset()

    def reset(self):
        self.board = [[0] * COLS for _ in range(ROWS)]
        self.turn = self.starter
        self.over = False
        self.votes = set()

    def has_moves(self):
        return any(v for row in self.board for v in row)

    def find_win(self, r, c):
        p = self.board[r][c]
        for dr, dc in DIRS:
            cells = [[r, c]]
            for s in (1, -1):
                rr, cc = r + dr * s, c + dc * s
                while 0 <= rr < ROWS and 0 <= cc < COLS and self.board[rr][cc] == p:
                    cells.append([rr, cc])
                    rr, cc = rr + dr * s, cc + dc * s
            if len(cells) >= 4:
                return cells
        return None

    def board_full(self):
        return all(self.board[0][c] != 0 for c in range(COLS))

    def broadcast(self, msg):
        for c in list(self.players.values()):
            c.send(msg)

    def state_msg(self, last=None):
        return {"type": "state", "board": self.board, "turn": self.turn, "last": last}

    def names(self):
        return {str(p): c.name for p, c in self.players.items()}


class Server:
    def __init__(self, host="0.0.0.0", port=5555):
        self.host, self.port = host, port
        self.lock = threading.RLock()
        self.clients = set()
        self.rooms = {}
        self.next_id = 1
        self.scores = self.load_scores()

    # ---------- scoreboard ----------
    def load_scores(self):
        try:
            with open(SCORE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}

    def save_scores(self):
        try:
            with open(SCORE_FILE, "w", encoding="utf-8") as f:
                json.dump(self.scores, f, indent=2)
        except OSError as e:
            print("[SERVER] Could not save scores:", e)

    def entry(self, name):
        return self.scores.setdefault(name, {"wins": 0, "losses": 0, "draws": 0})

    def record_win(self, winner, loser):
        self.entry(winner)["wins"] += 1
        self.entry(loser)["losses"] += 1
        self.save_scores()

    def record_draw(self, a, b):
        self.entry(a)["draws"] += 1
        self.entry(b)["draws"] += 1
        self.save_scores()

    def top_scores(self, n=10):
        rows = [{"name": k, **v} for k, v in self.scores.items()]
        rows.sort(key=lambda r: (-r["wins"], r["losses"], -r["draws"], r["name"]))
        return rows[:n]

    # ---------- lobby ----------
    def lobby_msg(self):
        rooms = [{"id": r.id, "name": r.name,
                  "players": [c.name for _, c in sorted(r.players.items())],
                  "playing": len(r.players) >= 2}
                 for r in self.rooms.values()]
        return {"type": "lobby", "rooms": rooms, "scores": self.top_scores()}

    def broadcast_lobby(self):
        msg = self.lobby_msg()
        for c in list(self.clients):
            if c.name and c.room is None:
                c.send(msg)

    # ---------- main loop ----------
    def run(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen()
        print(f"[SERVER] Listening on {self.host}:{self.port}")
        print(f"[SERVER] Scores file: {SCORE_FILE}")
        while True:
            conn, addr = srv.accept()
            client = Client(conn, addr)
            with self.lock:
                self.clients.add(client)
            print(f"[SERVER] Connection from {addr}")
            threading.Thread(target=self.handle, args=(client,), daemon=True).start()

    def handle(self, client):
        try:
            with client.conn.makefile("r", encoding="utf-8") as f:
                for line in f:
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    with self.lock:
                        self.on_message(client, msg)
        except OSError:
            pass
        finally:
            with self.lock:
                self.leave_room(client, quiet=True)
                self.clients.discard(client)
                print(f"[SERVER] {client.name or client.addr} disconnected")
                self.broadcast_lobby()
            client.conn.close()

    # ---------- dispatch ----------
    def on_message(self, client, msg):
        kind = msg.get("type")
        if client.name is None:
            if kind == "hello":
                base = (str(msg.get("name") or "")).strip()[:12] or "Player"
                taken = {c.name for c in self.clients if c.name}
                name, i = base, 2
                while name in taken:
                    name = f"{base}{i}"
                    i += 1
                client.name = name
                print(f"[SERVER] {client.addr} is now '{name}'")
                client.send({"type": "hello_ok", "name": name})
                client.send(self.lobby_msg())
            return
        if kind == "chat":
            self.chat(client, msg)
        elif kind == "create_room":
            self.create_room(client, msg)
        elif kind == "join_room":
            self.join_room(client, msg.get("room"))
        elif kind == "leave_room":
            self.leave_room(client)
        elif kind == "move":
            self.move(client, msg)
        elif kind == "restart":
            self.restart(client)

    # ---------- chat ----------
    def chat(self, client, msg):
        text = str(msg.get("text", "")).strip()[:120]
        if not text:
            return
        out = {"type": "chat", "from": client.name, "text": text}
        if client.room:
            out["scope"] = "room"
            client.room.broadcast(out)
        else:
            out["scope"] = "lobby"
            for c in list(self.clients):
                if c.name and c.room is None:
                    c.send(out)

    # ---------- rooms ----------
    def create_room(self, client, msg):
        if client.room:
            return
        if len(self.rooms) >= MAX_ROOMS:
            client.send({"type": "error", "msg": "Too many rooms"})
            return
        name = str(msg.get("name") or f"{client.name}'s room").strip()[:20]
        room = Room(self.next_id, name)
        self.next_id += 1
        self.rooms[room.id] = room
        print(f"[SERVER] Room {room.id} '{room.name}' created by {client.name}")
        self.enter(client, room)

    def join_room(self, client, rid):
        if client.room:
            return
        room = self.rooms.get(rid)
        if room is None:
            client.send({"type": "error", "msg": "Room no longer exists"})
            self.broadcast_lobby()
        elif len(room.players) >= 2:
            client.send({"type": "error", "msg": "Room is full"})
        else:
            self.enter(client, room)

    def enter(self, client, room):
        pid = 1 if 1 not in room.players else 2
        room.players[pid] = client
        client.room, client.pid = room, pid
        client.send({"type": "joined", "room": room.id, "room_name": room.name, "player": pid})
        room.broadcast({"type": "players", "names": room.names()})
        if len(room.players) == 2:
            room.starter = 1
            room.reset()
            room.broadcast(room.state_msg())
        else:
            client.send({"type": "waiting"})
        self.broadcast_lobby()

    def leave_room(self, client, quiet=False):
        room = client.room
        if room is None:
            return
        forfeit = False
        others = [c for c in room.players.values() if c is not client]
        if others and not room.over and room.has_moves():
            # leaving in the middle of a game = forfeit
            forfeit = True
            self.record_win(others[0].name, client.name)
        room.players.pop(client.pid, None)
        client.room, client.pid = None, 0
        if not room.players:
            self.rooms.pop(room.id, None)
        else:
            room.reset()
            room.broadcast({"type": "opponent_left", "forfeit": forfeit})
            room.broadcast({"type": "players", "names": room.names()})
        if not quiet:
            client.send({"type": "left"})
        self.broadcast_lobby()

    # ---------- game ----------
    def move(self, client, msg):
        room, pid = client.room, client.pid
        if room is None or len(room.players) < 2:
            return
        if room.over or room.turn != pid:
            client.send({"type": "error", "msg": "Not your turn"})
            return
        col = msg.get("col")
        if not isinstance(col, int) or not 0 <= col < COLS:
            return
        row = next((r for r in range(ROWS - 1, -1, -1) if room.board[r][col] == 0), None)
        if row is None:
            client.send({"type": "error", "msg": "Column is full"})
            return
        room.board[row][col] = pid
        cells = room.find_win(row, col)
        if cells:
            room.over = True
            room.broadcast(room.state_msg([row, col]))
            room.broadcast({"type": "win", "winner": pid, "cells": cells})
            loser = room.players[2 if pid == 1 else 1]
            self.record_win(client.name, loser.name)
            self.broadcast_lobby()
        elif room.board_full():
            room.over = True
            room.broadcast(room.state_msg([row, col]))
            room.broadcast({"type": "draw"})
            self.record_draw(room.players[1].name, room.players[2].name)
            self.broadcast_lobby()
        else:
            room.turn = 2 if pid == 1 else 1
            room.broadcast(room.state_msg([row, col]))

    def restart(self, client):
        room = client.room
        if room is None or not room.over or len(room.players) < 2:
            return
        room.votes.add(client.pid)
        if len(room.votes) == 2:
            room.starter = 2 if room.starter == 1 else 1
            room.reset()
            room.broadcast(room.state_msg())
        else:
            client.send({"type": "restart_wait"})


if __name__ == "__main__":
    host = sys.argv[1] if len(sys.argv) > 1 else "0.0.0.0"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 5555
    try:
        Server(host, port).run()
    except KeyboardInterrupt:
        print("\n[SERVER] Stopped")
