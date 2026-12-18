"""
Connect 4 - Client (pygame): menu -> lobby (rooms, scoreboard, chat) -> game (+ room chat)
Usage: python client.py
Requires: pip install pygame
"""
import array
import json
import math
import queue
import socket
import sys
import threading

import pygame

ROWS, COLS = 6, 7
CELL, TOP, BOTTOM = 90, 90, 60
BW = COLS * CELL                 # board width (630)
PANEL = 300                      # chat panel width
W, H = BW + PANEL, TOP + ROWS * CELL + BOTTOM
DEFAULT_PORT = 5555
R = 36                           # piece radius

BG = (14, 18, 38)
PANEL_BG = (20, 26, 54)
BOARD = (28, 60, 150)
BOARD_DARK = (18, 42, 115)
HOLE = (14, 18, 38)
P_COLORS = {1: (235, 64, 82), 2: (255, 201, 40)}
P_NAMES = {1: "Red", 2: "Yellow"}
WHITE = (240, 244, 255)
GRAY = (140, 150, 180)
GREEN = (80, 220, 140)
GOLD = (255, 201, 40)
SILVER = (200, 208, 224)
BRONZE = (214, 140, 90)

DIRS = [(0, 1), (1, 0), (1, 1), (1, -1)]


# ======================= Sounds (synthesized, no files needed) =======================
def tone(freq, dur, vol=0.35, sr=44100):
    n = int(sr * dur)
    buf = array.array("h")
    for i in range(n):
        env = min(1.0, i / (sr * 0.01)) * (1 - i / n) ** 1.5
        buf.append(int(32767 * vol * env * math.sin(2 * math.pi * freq * i / sr)))
    return buf


def seq(*tones):
    out = array.array("h")
    for t in tones:
        out.extend(t)
    return out


def make_sound(buf):
    return pygame.mixer.Sound(buffer=buf.tobytes())


class Sounds:
    def __init__(self):
        self.ok = True
        try:
            pygame.mixer.init(frequency=44100, size=-16, channels=1)
            self.drop = make_sound(seq(tone(180, 0.12, 0.5), tone(120, 0.1, 0.4)))
            self.good = make_sound(seq(tone(523, 0.09), tone(659, 0.09), tone(784, 0.14)))
            self.win = make_sound(seq(tone(523, 0.12), tone(659, 0.12), tone(784, 0.12),
                                      tone(1047, 0.35, 0.4)))
            self.lose = make_sound(seq(tone(392, 0.2), tone(330, 0.2), tone(262, 0.2),
                                       tone(196, 0.45, 0.4)))
            self.draw = make_sound(seq(tone(300, 0.2), tone(300, 0.2)))
            self.join = make_sound(seq(tone(440, 0.1), tone(660, 0.15)))
            self.error = make_sound(tone(120, 0.18, 0.5))
            self.msg = make_sound(seq(tone(880, 0.06, 0.2), tone(1175, 0.08, 0.2)))
            self.click = make_sound(tone(600, 0.05, 0.25))
        except Exception as e:  # no audio device
            print("Audio disabled:", e)
            self.ok = False

    def play(self, name):
        if self.ok:
            getattr(self, name).play()


# ======================= Networking =======================
class Net:
    def __init__(self):
        self.sock = None
        self.inbox = queue.Queue()

    def connect(self, host, port):
        self.sock = socket.create_connection((host, port), timeout=5)
        self.sock.settimeout(None)
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            with self.sock.makefile("r", encoding="utf-8") as f:
                for line in f:
                    try:
                        self.inbox.put(json.loads(line))
                    except json.JSONDecodeError:
                        pass
        except OSError:
            pass
        self.inbox.put({"type": "disconnected"})

    def send(self, msg):
        if not self.sock:
            return
        try:
            self.sock.sendall((json.dumps(msg) + "\n").encode())
        except OSError:
            self.inbox.put({"type": "disconnected"})


# ======================= Drawing helpers =======================
def line_length(board, r, c):
    p = board[r][c]
    best = 1
    for dr, dc in DIRS:
        n = 1
        for s in (1, -1):
            rr, cc = r + dr * s, c + dc * s
            while 0 <= rr < ROWS and 0 <= cc < COLS and board[rr][cc] == p:
                n += 1
                rr, cc = rr + dr * s, cc + dc * s
        best = max(best, n)
    return best


def shade(color, k):
    return tuple(max(0, min(255, int(v * k))) for v in color)


def draw_piece(surf, x, y, color, radius=R):
    pygame.draw.circle(surf, shade(color, 0.65), (x, y + 3), radius)
    pygame.draw.circle(surf, color, (x, y), radius)
    pygame.draw.circle(surf, tuple(min(255, v + 45) for v in color),
                       (x - radius // 5, y - radius // 5), int(radius // 2.6))
    pygame.draw.circle(surf, shade(color, 0.85), (x, y), radius, 3)


def draw_text(surf, text, font, color, center):
    img = font.render(text, True, color)
    surf.blit(img, img.get_rect(center=center))


def blit_text(surf, text, font, color, pos):
    surf.blit(font.render(text, True, color), pos)


def fit(text, font, maxw):
    if font.size(text)[0] <= maxw:
        return text
    while text and font.size(text + "..")[0] > maxw:
        text = text[:-1]
    return text + ".."


def wrap_text(text, font, maxw):
    lines, cur = [], ""
    for word in text.split(" "):
        test = (cur + " " + word).strip()
        if font.size(test)[0] <= maxw:
            cur = test
            continue
        if cur:
            lines.append(cur)
        while font.size(word)[0] > maxw and len(word) > 1:
            k = len(word)
            while k > 1 and font.size(word[:k])[0] > maxw:
                k -= 1
            lines.append(word[:k])
            word = word[k:]
        cur = word
    if cur:
        lines.append(cur)
    return lines or [""]


def draw_chat(surf, rect, msgs, font):
    """Draw the newest messages anchored to the bottom of rect."""
    lh = font.get_linesize()
    maxlines = max(1, rect.h // lh)
    lines = []
    for sender, text, color in reversed(msgs):
        wrapped = wrap_text(f"{sender}: {text}" if sender else text, font, rect.w - 8)
        for ln in reversed(wrapped):
            lines.append((ln, color))
        if len(lines) >= maxlines:
            break
    y = rect.bottom - lh
    for ln, color in lines[:maxlines]:
        surf.blit(font.render(ln, True, color), (rect.x + 4, y))
        y -= lh


def draw_input(surf, rect, text, font, active, blink, placeholder=""):
    pygame.draw.rect(surf, BOARD_DARK, rect, border_radius=10)
    pygame.draw.rect(surf, GREEN if active else BOARD, rect, 2, border_radius=10)
    shown = text
    while shown and font.size(shown)[0] > rect.w - 26:
        shown = shown[1:]
    if not text and placeholder:
        img = font.render(placeholder, True, GRAY)
    else:
        img = font.render(shown + ("|" if active and blink else ""), True, WHITE)
    surf.blit(img, (rect.x + 12, rect.centery - img.get_height() // 2))


def draw_button(surf, rect, label, font, color, hover):
    c = shade(color, 1.15) if hover else color
    pygame.draw.rect(surf, c, rect, border_radius=10)
    draw_text(surf, label, font, (10, 20, 30), rect.center)


# ======================= Main app =======================
class App:
    ROW_X, ROW_W, ROW_Y0, ROW_H, ROW_STEP, MAX_ROWS = 30, 570, 100, 52, 58, 6

    def __init__(self):
        pygame.init()
        pygame.display.set_caption("Connect 4 - Network Edition")
        self.screen = pygame.display.set_mode((W, H))
        self.clock = pygame.time.Clock()
        self.f_big = pygame.font.SysFont("arial", 54, bold=True)
        self.f_mid = pygame.font.SysFont("arial", 26, bold=True)
        self.f_small = pygame.font.SysFont("arial", 19)
        self.f_tiny = pygame.font.SysFont("arial", 16)
        self.sounds = Sounds()
        self.net = Net()

        # menu
        self.scene = "menu"
        self.ip, self.name, self.focus, self.menu_msg = "127.0.0.1", "", "ip", ""
        self.ip_rect = pygame.Rect(0, 0, 380, 54)
        self.ip_rect.center = (W // 2, 385)
        self.name_rect = pygame.Rect(0, 0, 380, 54)
        self.name_rect.center = (W // 2, 490)

        # lobby
        self.my_name = ""
        self.rooms, self.scores = [], []
        self.lobby_chat = []
        self.chat_in = ""
        self.create_rect = pygame.Rect(30, 452, 570, 40)
        self.lobby_chat_rect = pygame.Rect(30, 524, 870, 110)
        self.lobby_input_rect = pygame.Rect(30, 640, 870, 38)

        # game
        self.leave_rect = pygame.Rect(W - 100, 10, 90, 28)
        self.game_chat_rect = pygame.Rect(BW + 10, 145, PANEL - 20, H - 145 - 58)
        self.game_input_rect = pygame.Rect(BW + 10, H - 52, PANEL - 20, 40)
        self.reset_game()

    # ---------- state ----------
    def reset_board(self):
        self.board = [[0] * COLS for _ in range(ROWS)]
        self.turn = 1
        self.over = False
        self.winner = 0
        self.win_cells = []
        self.draw_game = False
        self.status = "Waiting for opponent..."
        self.anim = None
        self.rematch_wait = False
        self.opponent_here = False

    def reset_game(self):
        self.reset_board()
        self.me = 0
        self.names = {}
        self.room_name = ""
        self.room_chat = []

    def add_chat(self, scope, sender, text, color):
        lst = self.room_chat if scope == "room" else self.lobby_chat
        lst.append((sender, text, color))
        del lst[:-100]

    def add_system(self, text, color=GRAY):
        self.add_chat("room" if self.scene == "game" else "lobby", None, text, color)

    # ---------- menu ----------
    def try_connect(self):
        host, _, port = self.ip.strip().partition(":")
        self.net = Net()
        try:
            self.net.connect(host or "127.0.0.1", int(port) if port else DEFAULT_PORT)
        except (OSError, ValueError) as e:
            self.menu_msg = f"Could not connect: {e}"
            self.sounds.play("error")
            return
        self.net.send({"type": "hello", "name": self.name.strip() or "Player"})
        self.menu_msg = "Connecting..."

    def menu_events(self, ev):
        if ev.type == pygame.MOUSEBUTTONDOWN:
            if self.ip_rect.collidepoint(ev.pos):
                self.focus = "ip"
            elif self.name_rect.collidepoint(ev.pos):
                self.focus = "name"
        elif ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_TAB:
                self.focus = "name" if self.focus == "ip" else "ip"
            elif ev.key == pygame.K_RETURN:
                self.try_connect()
            elif ev.key == pygame.K_BACKSPACE:
                if self.focus == "ip":
                    self.ip = self.ip[:-1]
                else:
                    self.name = self.name[:-1]
            elif ev.unicode and ev.unicode.isprintable():
                if self.focus == "ip" and (ev.unicode.isalnum() or ev.unicode in ".:-"):
                    self.ip += ev.unicode
                elif self.focus == "name" and len(self.name) < 12:
                    self.name += ev.unicode

    def draw_menu(self):
        s = self.screen
        s.fill(BG)
        t = pygame.time.get_ticks() / 1000
        for i, col in enumerate((P_COLORS[1], P_COLORS[2], P_COLORS[1], P_COLORS[2])):
            draw_piece(s, W // 2 - 135 + i * 90, 110 + int(math.sin(t * 3 + i) * 12), col, 32)
        draw_text(s, "CONNECT 4", self.f_big, WHITE, (W // 2, 210))
        draw_text(s, "Network Edition", self.f_mid, GRAY, (W // 2, 258))
        blink = int(t * 2) % 2 == 0
        draw_text(s, "Server IP  (host or host:port)", self.f_small, GRAY, (W // 2, 345))
        draw_input(s, self.ip_rect, self.ip, self.f_mid, self.focus == "ip", blink)
        draw_text(s, "Your name", self.f_small, GRAY, (W // 2, 450))
        draw_input(s, self.name_rect, self.name, self.f_mid, self.focus == "name", blink, "Player")
        draw_text(s, "TAB to switch field  -  ENTER to connect", self.f_small, GREEN, (W // 2, 555))
        if self.menu_msg:
            draw_text(s, self.menu_msg, self.f_small, P_COLORS[1] if "not" in self.menu_msg
                      or "Disc" in self.menu_msg else GRAY, (W // 2, 600))

    # ---------- shared chat input ----------
    def chat_key(self, ev):
        if ev.key == pygame.K_RETURN:
            text = self.chat_in.strip()
            if text:
                self.net.send({"type": "chat", "text": text})
            self.chat_in = ""
        elif ev.key == pygame.K_BACKSPACE:
            self.chat_in = self.chat_in[:-1]
        elif ev.unicode and ev.unicode.isprintable() and len(self.chat_in) < 120:
            self.chat_in += ev.unicode

    # ---------- lobby ----------
    def row_rect(self, i):
        return pygame.Rect(self.ROW_X, self.ROW_Y0 + i * self.ROW_STEP, self.ROW_W, self.ROW_H)

    def lobby_events(self, ev):
        if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            if self.create_rect.collidepoint(ev.pos):
                self.sounds.play("click")
                self.net.send({"type": "create_room"})
                return
            for i, room in enumerate(self.rooms[:self.MAX_ROWS]):
                if self.row_rect(i).collidepoint(ev.pos) and not room["playing"]:
                    self.sounds.play("click")
                    self.net.send({"type": "join_room", "room": room["id"]})
                    return
        elif ev.type == pygame.KEYDOWN:
            self.chat_key(ev)

    def draw_lobby(self):
        s = self.screen
        s.fill(BG)
        mp = pygame.mouse.get_pos()
        t = pygame.time.get_ticks() / 1000
        blink = int(t * 2) % 2 == 0

        blit_text(s, "LOBBY", self.f_mid, WHITE, (30, 18))
        blit_text(s, f"playing as {self.my_name}", self.f_small, GREEN, (135, 24))
        blit_text(s, "ROOMS  -  click one to join", self.f_small, GRAY, (30, 74))

        # rooms
        if not self.rooms:
            draw_text(s, "No rooms yet - create one!", self.f_small, GRAY, (30 + self.ROW_W // 2, 200))
        for i, room in enumerate(self.rooms[:self.MAX_ROWS]):
            rect = self.row_rect(i)
            joinable = not room["playing"]
            hover = joinable and rect.collidepoint(mp)
            pygame.draw.rect(s, BOARD if hover else BOARD_DARK, rect, border_radius=12)
            pygame.draw.rect(s, BOARD, rect, 2, border_radius=12)
            blit_text(s, fit(room["name"], self.f_mid, 330), self.f_mid, WHITE, (rect.x + 14, rect.y + 4))
            who = " vs ".join(room["players"]) if room["players"] else "empty"
            if joinable:
                who += "  (waiting)"
            blit_text(s, fit(who, self.f_tiny, 360), self.f_tiny, GRAY, (rect.x + 14, rect.y + 32))
            chip = pygame.Rect(rect.right - 104, rect.y + 11, 90, 30)
            pygame.draw.rect(s, GREEN if joinable else (90, 96, 120), chip, border_radius=8)
            draw_text(s, "JOIN" if joinable else "PLAYING", self.f_small, (10, 20, 30), chip.center)
        draw_button(s, self.create_rect, "+  Create Room", self.f_mid, GREEN,
                    self.create_rect.collidepoint(mp))

        # scoreboard
        panel = pygame.Rect(620, 80, 280, 412)
        pygame.draw.rect(s, PANEL_BG, panel, border_radius=14)
        pygame.draw.rect(s, BOARD, panel, 2, border_radius=14)
        draw_text(s, "SCOREBOARD", self.f_mid, GOLD, (panel.centerx, 106))
        for x, label in ((790, "W"), (826, "L"), (862, "D")):
            draw_text(s, label, self.f_tiny, GRAY, (x, 140))
        if not self.scores:
            draw_text(s, "No games played yet", self.f_tiny, GRAY, (panel.centerx, 200))
        medals = (GOLD, SILVER, BRONZE)
        for i, row in enumerate(self.scores[:10]):
            y = 168 + i * 30
            color = GREEN if row["name"] == self.my_name else WHITE
            if i < 3:
                pygame.draw.circle(s, medals[i], (642, y), 9)
                draw_text(s, str(i + 1), self.f_tiny, (10, 20, 30), (642, y))
            else:
                draw_text(s, str(i + 1), self.f_tiny, GRAY, (642, y))
            blit_text(s, fit(row["name"], self.f_small, 120), self.f_small, color, (660, y - 11))
            for x, key in ((790, "wins"), (826, "losses"), (862, "draws")):
                draw_text(s, str(row[key]), self.f_small, color, (x, y))

        # lobby chat
        blit_text(s, "LOBBY CHAT", self.f_small, GRAY, (30, 502))
        pygame.draw.rect(s, PANEL_BG, self.lobby_chat_rect, border_radius=10)
        draw_chat(s, self.lobby_chat_rect.inflate(-8, -8), self.lobby_chat, self.f_small)
        draw_input(s, self.lobby_input_rect, self.chat_in, self.f_small, True, blink,
                   "Type a message and press ENTER...")

    # ---------- network messages ----------
    def handle_msg(self, m):
        k = m["type"]
        if k == "hello_ok":
            self.my_name = m["name"]
            self.scene = "lobby"
            self.menu_msg = ""
            self.sounds.play("join")
        elif k == "lobby":
            self.rooms, self.scores = m["rooms"], m["scores"]
        elif k == "joined":
            self.reset_game()
            self.me = m["player"]
            self.room_name = m["room_name"]
            self.scene = "game"
            self.chat_in = ""
            self.sounds.play("join")
        elif k == "left":
            self.scene = "lobby"
            self.reset_game()
        elif k == "players":
            new = {int(p): n for p, n in m["names"].items()}
            for p, n in new.items():
                if n != self.names.get(p) and n != self.my_name:
                    self.add_chat("room", None, f"{n} joined the room", GRAY)
                    self.sounds.play("join")
            self.names = new
        elif k == "waiting":
            self.status = "Waiting for opponent..."
            self.opponent_here = False
        elif k == "state":
            self.opponent_here = True
            self.over, self.winner, self.draw_game = False, 0, False
            self.win_cells = []
            self.rematch_wait = False
            self.turn = m["turn"]
            self.board = m["board"]
            last = m["last"]
            if last is None:
                self.sounds.play("join")
            else:
                r, c = last
                self.anim = dict(row=r, col=c, player=self.board[r][c], y=TOP - CELL / 2,
                                 vy=0.0, target=TOP + r * CELL + CELL / 2,
                                 good=line_length(self.board, r, c) >= 3)
        elif k == "win":
            self.over, self.winner, self.win_cells = True, m["winner"], m["cells"]
            self.sounds.play("win" if self.winner == self.me else "lose")
        elif k == "draw":
            self.over, self.draw_game = True, True
            self.sounds.play("draw")
        elif k == "restart_wait":
            self.rematch_wait = True
        elif k == "opponent_left":
            self.reset_board()
            if m.get("forfeit"):
                self.status = "Opponent left - you win by forfeit!"
            else:
                self.status = "Opponent left. Waiting for a new one..."
            self.add_chat("room", None, "Opponent left the room", GRAY)
        elif k == "chat":
            mine = m["from"] == self.my_name
            self.add_chat(m.get("scope", "lobby"), m["from"], m["text"], GREEN if mine else WHITE)
            if not mine:
                self.sounds.play("msg")
        elif k == "error":
            self.sounds.play("error")
            self.add_system(m.get("msg", "Error"), P_COLORS[1])
        elif k == "disconnected":
            self.menu_msg = "Disconnected from server"
            self.scene = "menu"
            self.reset_game()

    # ---------- game ----------
    def game_events(self, ev):
        if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            if self.leave_rect.collidepoint(ev.pos):
                self.sounds.play("click")
                self.net.send({"type": "leave_room"})
            elif ev.pos[0] < BW:
                if self.over:
                    if not self.rematch_wait:
                        self.net.send({"type": "restart"})
                elif self.opponent_here and self.turn == self.me and not self.anim:
                    self.net.send({"type": "move", "col": min(COLS - 1, ev.pos[0] // CELL)})
        elif ev.type == pygame.KEYDOWN:
            self.chat_key(ev)

    def status_text(self):
        if not self.me:
            return "Connecting...", GRAY
        if self.draw_game:
            return "It's a draw!  Click the board for a rematch", WHITE
        if self.over:
            if self.rematch_wait:
                return "Waiting for opponent to accept rematch...", GRAY
            if self.winner == self.me:
                return "YOU WIN!  Click the board for a rematch", GREEN
            return f"{P_NAMES[self.winner]} wins.  Click for a rematch", P_COLORS[self.winner]
        if not self.opponent_here:
            return self.status, GRAY
        if self.turn == self.me:
            return "Your turn - click a column", GREEN
        return "Opponent is thinking...", GRAY

    def draw_game_scene(self):
        s = self.screen
        s.fill(BG)
        t = pygame.time.get_ticks() / 1000
        blink = int(t * 2) % 2 == 0

        # header
        if self.me:
            draw_piece(s, 40, 45, P_COLORS[self.me], 22)
            blit_text(s, f"You are {P_NAMES[self.me]}", self.f_small, WHITE, (72, 34))
        if self.opponent_here and not self.over:
            blit_text(s, "Turn:", self.f_small, GRAY, (BW - 110, 34))
            draw_piece(s, BW - 36, 45, P_COLORS[self.turn], 20)

        # hover ghost
        mx, _ = pygame.mouse.get_pos()
        if self.opponent_here and not self.over and self.turn == self.me and not self.anim and mx < BW:
            col = min(COLS - 1, mx // CELL)
            draw_piece(s, col * CELL + CELL // 2, 52 + int(math.sin(t * 6) * 4), P_COLORS[self.me], 30)

        # falling piece (behind the board)
        if self.anim:
            a = self.anim
            draw_piece(s, a["col"] * CELL + CELL // 2, int(a["y"]), P_COLORS[a["player"]])

        # board
        pygame.draw.rect(s, BOARD, (0, TOP, BW, ROWS * CELL), border_radius=18)
        for r in range(ROWS):
            for c in range(COLS):
                x, y = c * CELL + CELL // 2, TOP + r * CELL + CELL // 2
                hidden = self.anim and self.anim["row"] == r and self.anim["col"] == c
                v = 0 if hidden else self.board[r][c]
                pygame.draw.circle(s, BOARD_DARK, (x, y), R + 4)
                if v:
                    draw_piece(s, x, y, P_COLORS[v])
                else:
                    pygame.draw.circle(s, HOLE, (x, y), R)
        if self.anim and self.anim["y"] > TOP:
            a = self.anim
            draw_piece(s, a["col"] * CELL + CELL // 2, int(a["y"]), P_COLORS[a["player"]])

        # winning glow
        if self.win_cells and not self.anim:
            pulse = 3 + int((math.sin(t * 8) + 1) * 3)
            for r, c in self.win_cells:
                pygame.draw.circle(s, WHITE, (c * CELL + CELL // 2, TOP + r * CELL + CELL // 2),
                                   R + pulse, 4)

        text, color = self.status_text()
        draw_text(s, text, self.f_mid, color, (BW // 2, TOP + ROWS * CELL + BOTTOM // 2))

        # right panel: room info + chat
        pygame.draw.rect(s, PANEL_BG, (BW, 0, PANEL, H))
        pygame.draw.line(s, BOARD, (BW, 0), (BW, H), 2)
        blit_text(s, fit(self.room_name, self.f_small, 170), self.f_small, WHITE, (BW + 14, 12))
        draw_button(s, self.leave_rect, "Leave", self.f_small, (230, 110, 110),
                    self.leave_rect.collidepoint(pygame.mouse.get_pos()))
        for p in (1, 2):
            y = 70 + (p - 1) * 30
            draw_piece(s, BW + 28, y, P_COLORS[p], 10)
            name = self.names.get(p) or "(waiting...)"
            label = name + ("  (you)" if p == self.me else "")
            col = WHITE if self.names.get(p) else GRAY
            blit_text(s, fit(label, self.f_small, 220), self.f_small, col, (BW + 48, y - 11))
            if self.opponent_here and not self.over and self.turn == p:
                blit_text(s, "<", self.f_mid, GOLD, (W - 30, y - 15))
        blit_text(s, "ROOM CHAT", self.f_tiny, GRAY, (BW + 14, 124))
        draw_chat(s, self.game_chat_rect, self.room_chat, self.f_small)
        draw_input(s, self.game_input_rect, self.chat_in, self.f_small, True, blink, "Type & press ENTER")

    # ---------- loop ----------
    def update(self, dt):
        if self.anim:
            a = self.anim
            a["vy"] += 2600 * dt
            a["y"] += a["vy"] * dt
            if a["y"] >= a["target"]:
                a["y"] = a["target"]
                self.sounds.play("good" if a["good"] else "drop")
                self.anim = None
        # read the next network messages only after the drop animation has finished
        for _ in range(10):
            if self.anim:
                break
            try:
                m = self.net.inbox.get_nowait()
            except queue.Empty:
                break
            self.handle_msg(m)

    def run(self):
        while True:
            dt = self.clock.tick(60) / 1000
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    pygame.quit()
                    sys.exit()
                if self.scene == "menu":
                    self.menu_events(ev)
                elif self.scene == "lobby":
                    self.lobby_events(ev)
                else:
                    self.game_events(ev)
            self.update(dt)
            {"menu": self.draw_menu, "lobby": self.draw_lobby, "game": self.draw_game_scene}[self.scene]()
            pygame.display.flip()


if __name__ == "__main__":
    App().run()
