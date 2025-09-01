# lol_thresh_hook_web.py
# RMB = A* move (+ tiny destination marker & smart attack-move on units).
# Q = hook (0.5s CD). Shift+Q = preview rope. W = lightning bolt (hits minions & heroes).
# R = meteor shower (eclipse-look circle + colorful comets). D = flash. S = stop.
# Terrain from map_collision.png (white=blocked). Turrets from dots on that image.
# Waves: 3 ranged + 3 melee per side (animated sprites). Click the "Spawn Both" HUD
# button (top-left) to instantly spawn a wave for BOTH teams.
# Blue minions are recolored from the red sprite to blue. White in sprites is transparent.

import os, sys, math, time, random, heapq, colorsys, pygame
Vec = pygame.math.Vector2
RNG = random.Random(42)

# ----------------------------- Tunables -----------------------------
WIN_W, WIN_H = 1280, 720
FPS = 120
SCALE_MAP = 1.0
UNIT_SCALE = 0.75
ENEMY_SPEED = 140
# Projectiles
PROJ_SPEED_SCALE = 1/3
PROJ_RADIUS = 2
# Hook
HOOK_SPEED = 780
HOOK_TTL   = 0.45               # range = HOOK_SPEED * HOOK_TTL
PREVIEW_REFRESH = 0.10
GRAPPLE_TIME    = 0.20
# W (Lightning)
W_SPEED     = 900
W_TTL       = 0.5
W_DMG_HERO  = 55
W_DMG_MINION= 40
# R (Meteor Shower)
R_RADIUS    = 140
R_DURATION  = 2.0
R_METEOR_EVERY = 0.12
R_METEOR_DMG_HERO = 28
R_METEOR_DMG_MINION = 36
# Flash
FLASH_MAX   = (HOOK_SPEED*HOOK_TTL)*0.5
FLASH_FX_TIME = 0.10
# A* grid
GRID_SIZE = 32
ALLOW_DIAGONAL = True
# Waves
WAVE_COOLDOWN = 6.0
RANGED_PER_WAVE = 3
MELEE_PER_WAVE  = 3
MAX_MINIONS = 60
# --------------------------------------------------------------------
BLUE, RED = 0, 1
COL = {"hpbg":(35,35,35),"hpok":(80,210,110),"hplo":(220,90,60),
       "white":(240,240,240),"bolt":(245,220,100),
       "q":(130,250,255),"q_web":(190,255,255),
       "blue":(80,160,255),"red":(255,90,90),"enemyhp":(255,165,0),
       "w":(255,240,120)}

def _make_flame_tex():
    s = pygame.Surface((64, 64), pygame.SRCALPHA)
    # base orange blob
    pygame.draw.ellipse(s, (255,140,0,210), pygame.Rect(8,18,48,30))
    pygame.draw.ellipse(s, (255,170,40,180), pygame.Rect(10,14,44,26))
    pygame.draw.ellipse(s, (255,200,80,150), pygame.Rect(14,10,36,22))
    # inner hot core
    pygame.draw.ellipse(s, (255,230,120,180), pygame.Rect(20,12,24,18))
    pygame.draw.ellipse(s, (255,255,190,200), pygame.Rect(24,14,16,14))
    # soft glow
    glow = pygame.Surface((64,64), pygame.SRCALPHA)
    pygame.draw.circle(glow, (255,160,50,90), (32,40), 30)
    pygame.draw.circle(glow, (255,160,50,60), (32,40), 40, 0)
    s.blit(glow, (0,0), special_flags=pygame.BLEND_PREMULTIPLIED)
    return s
# ====== R — Eclipse + Falling Comets ======
R_RADIUS          = 140
R_DURATION        = 2.0
R_SPAWN_EVERY     = 0.11       # how often a comet spawns while R is active
R_COMET_TRAVEL    = 0.55       # time a comet spends falling
R_COMET_AOE       = 36         # impact radius
R_COMET_DMG_HERO  = 28
R_COMET_DMG_MINION= 36

def _eclipse_ring_surface(r):
    """Build a tilted eclipse ring with gradient + highlight."""
    surf = pygame.Surface((r*2+44, r+44), pygame.SRCALPHA)
    rr   = surf.get_rect()

    # radial-ish gradient (dark center -> lighter edge)
    for i in range(r, 0, -3):
        t = i / r
        col = (int(30+90*(1-t)), int(40+110*(1-t)), int(60+140*(1-t)), int(70*(1-t)+40))
        pygame.draw.ellipse(surf, col, rr.inflate(-i, -i//2))

    # bright outer rim + inner shadow for depth
    pygame.draw.ellipse(surf, (255,200,120,190), rr.inflate(-6,-3), 3)
    pygame.draw.ellipse(surf, (10,15,25,90), rr.inflate(-int(r*0.33), -int(r*0.20)), 2)

    # highlight arc
    pygame.draw.arc(surf, (255,230,170,210), rr.inflate(-12,-6),
                    math.radians(205), math.radians(305), 3)

    # tilt (squash Y)
    return pygame.transform.smoothscale(surf, (rr.w, int(rr.h*0.60)))

class _FallingComet:
    """Simple z-fall fake: grows shadow, fast trail, impact flash + AoE."""
    __slots__ = ("start","end","t","ttl","shadow_max","hit","color_shift")
    def __init__(self, start, end):
        self.start = Vec(start)
        self.end   = Vec(end)
        self.t     = 0.0
        self.ttl   = R_COMET_TRAVEL
        self.shadow_max = 26 + RNG.randint(-4,5)
        self.hit   = False
        self.color_shift = RNG.uniform(-0.08, 0.08)  # variety

    def update(self, dt, world):
        if self.hit: return
        self.t   += dt
        self.ttl -= dt
        if self.ttl <= 0:
            self.hit = True
            # damage on impact
            for e in world.units_in_circle(world.hero.team, self.end, R_COMET_AOE):
                if isinstance(e, (Hero, EnemyHero)) and hasattr(e, "receive"):
                    e.receive(R_COMET_DMG_HERO)
                elif hasattr(e, "take"):
                    e.take(R_COMET_DMG_MINION)
            # tiny flash FX
            world.effects.append(FlashFX(self.end))

    def alive(self): return not self.hit

    def draw(self, surf, cam):
        if self.hit: return
        # position along line
        p = self.start.lerp(self.end, min(1.0, self.t / R_COMET_TRAVEL))
        p -= cam.pos

        # shadow at ground (grows as it falls)
        s_t = min(1.0, self.t / R_COMET_TRAVEL)
        shadow_r = int(6 + s_t * self.shadow_max)
        sh = pygame.Surface((shadow_r*2, shadow_r, ), pygame.SRCALPHA)
        pygame.draw.ellipse(sh, (0,0,0,int(40+140*s_t)), sh.get_rect())
        surf.blit(sh, sh.get_rect(center=(int(self.end.x-cam.pos.x), int(self.end.y-cam.pos.y)+4)))

        # trail (tapered)
        tail = Vec(self.start.lerp(self.end, max(0.0, s_t-0.14))) - cam.pos
        pygame.draw.line(surf, (255,200,120), (int(tail.x),int(tail.y)), (int(p.x),int(p.y)), 4)
        pygame.draw.line(surf, (255,170,70),  (int(tail.x),int(tail.y)), (int(p.x),int(p.y)), 2)

        # head
        hue = 0.09 + self.color_shift
        r = 255; g = int(200+55*math.sin(self.t*25)); b = int(80+40*math.cos(self.t*17))
        pygame.draw.circle(surf, (r,g,b), (int(p.x),int(p.y)), 4)

class MeteorShower:
    __slots__=("center","radius","ttl","tick","ring","flame_tex","flames","comets","spawn_timer")
    def __init__(self, center, radius=R_RADIUS, duration=R_DURATION, team=None):
        self.center = Vec(center)
        self.radius = radius
        self.ttl    = duration
        self.tick   = 0.0
        self.ring   = _eclipse_ring_surface(int(radius))
        self.flame_tex = _make_flame_tex()
        self.flames = []
        self.comets = []
        self.spawn_timer = 0.0
        RNG.seed(7)
        # 3 inner “fires”
        for ang, dist, sc in [(0.3,0.42,1.00),(2.2,0.55,1.15),(4.2,0.48,0.90)]:
            off = Vec(math.cos(ang), math.sin(ang)) * (self.radius*dist)
            self.flames.append([off, sc, RNG.uniform(0,1.0)])

    def update(self, dt, world):
        self.ttl  -= dt
        self.tick += dt

        # spawn falling comets around the ring → toward random points inside
        self.spawn_timer -= dt
        if self.spawn_timer <= 0 and self.ttl > 0:
            self.spawn_timer = R_SPAWN_EVERY
            ang = RNG.uniform(0, math.tau)
            rim = self.center + Vec(math.cos(ang), math.sin(ang)) * self.radius
            goal = self.center + Vec(RNG.uniform(-0.5,0.5)*self.radius*0.85,
                                     RNG.uniform(-0.5,0.5)*self.radius*0.65)
            self.comets.append(_FallingComet(rim, goal))

        # update comets
        for c in self.comets: c.update(dt, world)
        self.comets = [c for c in self.comets if c.alive()]

    def alive(self): return self.ttl > 0 or len(self.comets) > 0

    def draw(self, surf, cam):
        c = self.center - cam.pos
        surf.blit(self.ring, self.ring.get_rect(center=(int(c.x), int(c.y))))

        # inner “fires”
        for off, base_sc, ph in self.flames:
            wob = 0.15*math.sin(6.0*self.tick + ph*5.0)
            sc = base_sc * (1.0 + wob)
            tex = pygame.transform.smoothscale(
                self.flame_tex,
                (int(self.flame_tex.get_width()*sc),
                 int(self.flame_tex.get_height()*sc))
            )
            pos = c + off.rotate_rad(0.35*math.sin(1.8*self.tick+ph))
            surf.blit(tex, tex.get_rect(center=(int(pos.x), int(pos.y))))

        # comets on top
        for comet in self.comets:
            comet.draw(surf, cam)

def clamp(v, lo, hi): return lo if v < lo else hi if v > hi else v
def find_first(paths):
    for p in paths:
        if os.path.isfile(p): return p
    return None

def load_map_image():
    cand = ["map.png", os.path.join("assets","map.png"), r"C:\Temp\map.png"]
    p = find_first(cand)
    if not p: raise FileNotFoundError("map.png not found")
    img = pygame.image.load(p)
    if SCALE_MAP != 1.0:
        w,h = img.get_size()
        img = pygame.transform.smoothscale(img, (int(w*SCALE_MAP), int(h*SCALE_MAP)))
    return img

def load_collision_image():
    cand = ["map_collision.png", os.path.join("assets","map_collision.png"), r"C:\Temp\map_collision.png"]
    p = find_first(cand)
    if not p: return None
    img = pygame.image.load(p)
    if SCALE_MAP != 1.0:
        w,h = img.get_size()
        img = pygame.transform.smoothscale(img, (int(w*SCALE_MAP), int(h*SCALE_MAP)))
    return img

def load_hero_fallback():
    s = pygame.Surface((64,64), pygame.SRCALPHA)
    pygame.draw.circle(s, COL["blue"], (32,32), 26)
    pygame.draw.circle(s, COL["white"], (32,32), 26, 2)
    return s

def _white_to_alpha(surf):
    img = surf.convert()
    img.set_colorkey((255,255,255))
    return img.convert_alpha()

def _recolor_red_to_blue(surf):
    img = surf.copy().convert_alpha()
    w,h = img.get_size()
    for y in range(h):
        for x in range(w):
            r,g,b,a = img.get_at((x,y))
            if a==0: continue
            if r>140 and r>g+20 and r>b+20:
                h_,s,v = colorsys.rgb_to_hsv(r/255.0,g/255.0,b/255.0)
                r2,g2,b2 = colorsys.hsv_to_rgb(210/360.0, s, v)
                img.set_at((x,y),(int(r2*255),int(g2*255),int(b2*255),a))
    return img

def load_animations():
    folder = "animations"
    def try_load(name):
        p = os.path.join(folder, name)
        return pygame.image.load(p) if os.path.isfile(p) else None
    frames_move = [f for f in (try_load("move1.png"), try_load("move2.png")) if f]
    frames_attack = [f for f in (try_load("attack1.png"), try_load("attack2.png"),
                                 try_load("attack3.png"), try_load("attack4.png")) if f]
    if not frames_move: frames_move = [load_hero_fallback()]
    if not frames_attack: frames_attack = frames_move[:1]
    def scale_list(frames):
        out=[]
        for raw in frames:
            img = _white_to_alpha(raw)
            w,h = img.get_size()
            scale = (56*UNIT_SCALE) / max(w,h)
            img = pygame.transform.smoothscale(img, (max(12,int(w*scale)), max(12,int(h*scale))))
            out.append(img.convert_alpha())
        return out
    base_move, base_attack = scale_list(frames_move), scale_list(frames_attack)
    blue_move = [_recolor_red_to_blue(f) for f in base_move]
    blue_attack = [_recolor_red_to_blue(f) for f in base_attack]
    return (base_move, base_attack), (blue_move, blue_attack)

class Camera:
    def __init__(self, w, h, ww, wh):
        self.w, self.h = w, h; self.ww, self.wh = ww, wh
        self.pos = Vec(0,0)
    def center_on(self, p):
        self.pos.x = clamp(p.x - self.w/2, 0, max(0, self.ww - self.w))
        self.pos.y = clamp(p.y - self.h/2, 0, max(0, self.wh - self.h))

class Entity:
    __slots__=("pos","r","hp","hpmax","team","alive","name")
    def __init__(self, pos, r, hp, team, name=""):
        self.pos=Vec(pos); self.r=int(r*UNIT_SCALE); self.hp=hp; self.hpmax=hp
        self.team=team; self.alive=True; self.name=name
    def take(self, dmg):
        if not self.alive: return
        self.hp -= dmg
        if self.hp <= 0: self.hp = 0; self.alive = False
    def draw_hp(self, surf, cam, color_override=None):
        if not self.alive: return
        w = int(self.r*2)
        x = int(self.pos.x - self.r - cam.pos.x)
        y = int(self.pos.y - self.r - cam.pos.y - 8)
        pygame.draw.rect(surf, COL["hpbg"], (x, y, w, 5))
        pct = self.hp/self.hpmax
        col = color_override or (COL["hpok"] if pct>=0.35 else COL["hplo"])
        pygame.draw.rect(surf, col, (x, y, int(w*pct), 5))

class Moving(Entity):
    __slots__=("speed_base","vel","stun_until","knock_until","slow_until","slow_factor",
               "dest","path","path_i","grapple_t","grapple_from","grapple_to","repath_cool")
    def __init__(self, pos, r, hp, team, speed, name=""):
        super().__init__(pos, r, hp, team, name)
        self.speed_base=speed; self.vel=Vec(0,0)
        self.stun_until=0.0; self.knock_until=0.0
        self.slow_until=0.0; self.slow_factor=1.0
        self.dest=None; self.path=None; self.path_i=0
        self.grapple_t = 0.0; self.grapple_from=None; self.grapple_to=None
        self.repath_cool = 0.0
    def stunned(self): return time.perf_counter() < self.stun_until
    def slowed(self):
        return self.slow_factor if time.perf_counter() < self.slow_until else 1.0
    def add_slow(self, duration, factor):
        now = time.perf_counter()
        self.slow_until = max(self.slow_until, now + duration)
        self.slow_factor = min(self.slow_factor, factor)
    def set_path(self, pts):
        self.path = pts if pts and len(pts)>0 else None
        self.path_i = 0
        self.dest = self.path[0] if self.path else None
    def _advance_waypoint(self):
        if not self.path: return
        if self.path_i+1 < len(self.path):
            self.path_i += 1
            self.dest = self.path[self.path_i]
        else:
            self.path=None; self.dest=None
    def start_grapple(self, world, target_world):
        dirn = (target_world - self.pos)
        if dirn.length_squared()==0: return
        u = dirn.normalize()
        end = Vec(target_world)
        for _ in range(40):
            if world.walkable(end, self.r): break
            end -= u*2.0
        end.x = clamp(end.x, self.r, world.ww-self.r)
        end.y = clamp(end.y, self.r, world.wh-self.r)
        self.grapple_from = Vec(self.pos)
        self.grapple_to = end
        self.grapple_t = GRAPPLE_TIME
        self.set_path(None)
    def _tick_grapple(self, dt, world):
        if self.grapple_t <= 0: return False
        self.grapple_t -= dt
        t = 1.0 - max(0.0, self.grapple_t/GRAPPLE_TIME)
        t = 1 - (1-t)*(1-t)
        self.pos = self.grapple_from.lerp(self.grapple_to, t)
        return True
    def move_direct(self, dt, world):
        if self._tick_grapple(dt, world): return
        if self.path and self.pos.distance_to(self.dest) < max(6, self.r*0.8):
            self._advance_waypoint()
        if self.stunned():
            self.vel *= 0.9; step = self.vel*dt
        else:
            eff = self.speed_base * self.slowed()
            if self.dest is None:
                self.vel.update(0,0); step = Vec()
            else:
                to = self.dest - self.pos
                if to.length_squared() < 9:
                    self.vel.update(0,0); step = Vec()
                else:
                    self.vel = to.normalize()*eff; step = self.vel*dt
        if step.length_squared()==0: return
        new = self.pos + step
        if world.walkable(new, self.r):
            self.pos = new
        else:
            nx = Vec(self.pos.x + step.x, self.pos.y)
            ny = Vec(self.pos.x, self.pos.y + step.y)
            moved = False
            if abs(step.x) >= abs(step.y):
                if world.walkable(nx, self.r): self.pos = nx; moved=True
                elif world.walkable(ny, self.r): self.pos = ny; moved=True
            else:
                if world.walkable(ny, self.r): self.pos = ny; moved=True
                elif world.walkable(nx, self.r): self.pos = nx; moved=True
            if not moved: self.vel.update(0,0)
        self.pos.x = clamp(self.pos.x, self.r, world.ww - self.r)
        self.pos.y = clamp(self.pos.y, self.r, world.wh - self.r)

class Turret(Entity):
    __slots__=("rng","cd","cool","spd","dmg")
    def __init__(self, pos, team):
        super().__init__(pos, 28, 900, team, "Turret")
        self.rng=320; self.cd=0.85; self.cool=RNG.uniform(0,0.3)
        self.spd=560*PROJ_SPEED_SCALE; self.dmg=34
    def update(self, dt, world):
        if not self.alive: return
        self.cool -= dt
        if self.cool>0: return
        tgt = world.find_target(self.pos, self.team, self.rng)
        if tgt:
            self.cool=self.cd
            world.spawn_bullet(self.pos, tgt.pos - self.pos, self.spd, PROJ_RADIUS, self.dmg, self.team, color=COL["bolt"])
    def draw(self, surf, cam):
        p = self.pos - cam.pos
        pygame.draw.circle(surf, COL["blue"] if self.team==BLUE else COL["red"], (int(p.x), int(p.y)), self.r)
        self.draw_hp(surf, cam, color_override=(None if self.team==BLUE else COL["enemyhp"]))

# --------------------- Sprite minions ---------------------
class SpriteMinion(Moving):
    __slots__=("frames_move","frames_attack","anim_t","anim_i","state","facing","attack_play")
    def _init_sprite(self, frames):
        self.frames_move = [f.convert_alpha() for f in frames[0]]
        self.frames_attack = [f.convert_alpha() for f in frames[1]]
        self.anim_t=0.0; self.anim_i=0; self.state="idle"; self.facing=Vec(1,0); self.attack_play=0.0
    def _tick_anim(self, dt, speed_hint):
        if self.attack_play>0:
            self.attack_play -= dt
            if self.attack_play<=0: self.state="move" if speed_hint>10 else "idle"
        else:
            self.state="move" if speed_hint>10 else "idle"
        rate = 0.12 if self.state=="move" else 0.10
        if self.state=="attack": rate = 0.07
        self.anim_t += dt
        if self.anim_t>=rate:
            self.anim_t=0.0
            if self.state=="attack":
                self.anim_i = min(self.anim_i+1, len(self.frames_attack)-1)
            else:
                n = max(1, len(self.frames_move))
                self.anim_i = (self.anim_i+1) % n
    def _current_frame(self):
        if self.state=="attack":
            frm = self.frames_attack[min(self.anim_i, len(self.frames_attack)-1)]
        elif self.state=="move":
            frm = self.frames_move[self.anim_i % max(1, len(self.frames_move))]
        else:
            frm = self.frames_move[0]
        flip = self.facing.x > 0
        return pygame.transform.flip(frm, flip, False)
    def draw(self, surf, cam):
        p = self.pos - cam.pos
        img = self._current_frame()
        rect = img.get_rect(center=(int(p.x), int(p.y)))
        surf.blit(img, rect)
        col = None if self.team==BLUE else COL["enemyhp"]
        self.draw_hp(surf, cam, color_override=col)

class RangedMinion(SpriteMinion):
    __slots__=("goal","cd","cool","rng","dmg","proj_spd")
    def __init__(self, pos, team, goal, frames):
        super().__init__(pos, 12, 160, team, 115, "Ranged")
        self.goal = goal; self._init_sprite(frames)
        self.cd=1.00; self.cool=RNG.uniform(0,0.6); self.rng=170; self.dmg=12
        self.proj_spd = 340*PROJ_SPEED_SCALE
    def update(self, dt, world):
        if not self.alive: return
        self.cool -= dt; self.repath_cool -= dt
        tgt = world.find_target(self.pos, self.team, self.rng)
        if tgt and self.pos.distance_to(tgt.pos) <= self.rng:
            self.set_path(None)
            self.facing = (tgt.pos - self.pos).normalize() if self.pos!=tgt.pos else self.facing
            if self.cool<=0:
                self.cool=self.cd
                world.spawn_bullet(self.pos, tgt.pos - self.pos, self.proj_spd, PROJ_RADIUS, self.dmg, self.team)
                self.state="attack"; self.attack_play=0.22; self.anim_i=0; self.anim_t=0.0
        else:
            if (self.dest is None) or (self.repath_cool<=0):
                self.set_path(world.find_path(self.pos, self.goal, self.r))
                self.repath_cool = 1.2
            if self.dest:
                d = self.dest - self.pos
                if d.length_squared()>1: self.facing = d.normalize()
        self.move_direct(dt, world)
        self._tick_anim(dt, self.vel.length())

class MeleeMinion(SpriteMinion):
    __slots__=("goal","cd","cool","rng","dmg")
    def __init__(self, pos, team, goal, frames):
        super().__init__(pos, 14, 220, team, 130, "Melee")
        self.goal = goal; self._init_sprite(frames)
        self.cd=0.8; self.cool=RNG.uniform(0,0.4); self.rng=26; self.dmg=22
    def update(self, dt, world):
        if not self.alive: return
        self.cool -= dt; self.repath_cool -= dt
        tgt = world.find_target(self.pos, self.team, 120)
        if tgt and self.pos.distance_to(tgt.pos) <= (self.rng + tgt.r):
            self.set_path(None)
            self.facing = (tgt.pos - self.pos).normalize() if self.pos!=tgt.pos else self.facing
            if self.cool<=0:
                self.cool=self.cd
                if isinstance(tgt, (Hero, EnemyHero)) and hasattr(tgt, "receive"):
                    tgt.receive(self.dmg)
                else:
                    tgt.take(self.dmg)
                self.state="attack"; self.attack_play=0.20; self.anim_i=0; self.anim_t=0.0
        else:
            if (self.dest is None) or (self.repath_cool<=0):
                self.set_path(world.find_path(self.pos, self.goal, self.r))
                self.repath_cool = 1.2
            if self.dest:
                d = self.dest - self.pos
                if d.length_squared()>1: self.facing = d.normalize()
        self.move_direct(dt, world)
        self._tick_anim(dt, self.vel.length())

# --------------------- Hero and Enemy ---------------------
class Hero(Moving):
    __slots__=("frames_move","frames_attack","anim_t","anim_i","state","facing",
               "atk_cd","atk_spd","atk_dmg","cds","cdmax","invuln_until",
               "world_ref","proj_spd","attack_playing","atk_target","basic_rng")
    def __init__(self, pos, team, frames_move, frames_attack):
        # SPEED HALVED (from ~260 to ~130)
        super().__init__(pos, 22, 600, team, 130, "Hero")
        self.frames_move=[f.convert_alpha() for f in frames_move]
        self.frames_attack=[f.convert_alpha() for f in frames_attack]
        self.anim_t=0.0; self.anim_i=0; self.state="idle"; self.facing=Vec(1,0)
        self.atk_spd=0.35; self.atk_cd=0.0; self.atk_dmg=100
        self.cds={"Q":0.0,"W":0.0,"R":0.0}
        self.cdmax={"Q":0.5,"W":1.2,"R":6.0}
        self.invuln_until=0.0; self.world_ref=None
        self.proj_spd = 620*PROJ_SPEED_SCALE
        self.attack_playing = 0.0
        self.atk_target = None
        self.basic_rng = 240
    def receive(self, dmg):
        if time.perf_counter()<self.invuln_until: return 0
        self.take(dmg); return dmg
    def trigger_attack_anim(self):
        self.state="attack"; self.attack_playing=0.28; self.anim_i=0; self.anim_t=0.0
    def _auto_basic(self, dt):
        if not self.atk_target or (not self.atk_target.alive):
            self.atk_target=None; return
        t = self.atk_target
        d = t.pos - self.pos
        if d.length_squared()>0: self.facing = d.normalize()
        if self.pos.distance_to(t.pos) <= (self.basic_rng - 6):
            self.set_path(None)
            if self.atk_cd==0.0:
                self.atk_cd=self.atk_spd
                self.trigger_attack_anim()
                self.world_ref.spawn_bullet(self.pos+self.facing*self.r, self.facing,
                                            self.proj_spd, PROJ_RADIUS, self.atk_dmg, self.team)
        else:
            p = self.world_ref.find_path(self.pos, t.pos, self.r)
            self.set_path(p)
    def update(self, dt, keys, mouse_world):
        if not self.alive: return
        if mouse_world is not None:
            d = mouse_world - self.pos
            if d.length_squared()>0: self.facing = d.normalize()
        for k in self.cds: self.cds[k]=max(0.0, self.cds[k]-dt)
        if self.atk_target: self._auto_basic(dt)
        self.move_direct(dt, self.world_ref)
        self.atk_cd=max(0.0, self.atk_cd-dt)
        if keys[pygame.K_SPACE] and self.atk_cd==0.0:
            self.atk_cd=self.atk_spd
            self.trigger_attack_anim()
            self.world_ref.spawn_bullet(self.pos+self.facing*self.r, self.facing, self.proj_spd, PROJ_RADIUS, self.atk_dmg, self.team)
        spd = self.vel.length()
        if self.attack_playing>0:
            self.attack_playing -= dt
            if self.attack_playing<=0: self.state="move" if spd>10 else "idle"
        else:
            self.state="move" if spd>10 else "idle"
        rate = 0.12 if self.state=="move" else 0.08
        if self.state=="attack": rate = 0.07
        self.anim_t += dt
        if self.anim_t>=rate:
            self.anim_t=0.0
            if self.state=="attack":
                self.anim_i = min(self.anim_i+1, len(self.frames_attack)-1)
            else:
                self.anim_i = (self.anim_i+1) % max(1, len(self.frames_move))
    def cast_hook(self):
        if self.cds["Q"]>0: return
        self.cds["Q"]=self.cdmax["Q"]
        self.trigger_attack_anim()
        self.world_ref.fire_hook(self)
    def cast_w(self):
        if self.cds["W"]>0: return
        self.cds["W"]=self.cdmax["W"]
        d = self.facing if self.facing.length_squared()>0 else Vec(1,0)
        self.world_ref.spawn_lightning(self.pos + d*self.r, d)
    def cast_r(self, target_world):
        if self.cds["R"]>0: return
        self.cds["R"]=self.cdmax["R"]
        self.world_ref.spawn_meteor_shower(target_world, R_RADIUS, R_DURATION)
    def cast_flash(self, target_world):
        world = self.world_ref
        start = Vec(self.pos)
        dirv = target_world - start
        if dirv.length_squared()==0: return
        u = dirv.normalize()
        max_end = start + u * min(FLASH_MAX, dirv.length())
        hit, before, after, width = world.first_wall_segment(start, u, min(FLASH_MAX, dirv.length()))
        if hit:
            if width <= FLASH_MAX:
                dest = after
                for _ in range(40):
                    if world.walkable(dest, self.r): break
                    dest += u*2.0
            else:
                dest = before
        else:
            dest = max_end
        dest.x = clamp(dest.x, self.r, world.ww-self.r)
        dest.y = clamp(dest.y, self.r, world.wh-self.r)
        world.spawn_flash_fx(start); world.spawn_flash_fx(dest)
        self.pos = dest; self.set_path(None)
    def _current_frame(self):
        if self.state=="attack": frm = self.frames_attack[min(self.anim_i, len(self.frames_attack)-1)]
        elif self.state=="move": frm = self.frames_move[self.anim_i % max(1, len(self.frames_move))]
        else: frm = self.frames_move[0]
        flip = self.facing.x > 0
        return pygame.transform.flip(frm, flip, False)
    def draw(self, surf, cam):
        p = self.pos - cam.pos
        img = self._current_frame()
        rect = img.get_rect(center=(int(p.x), int(p.y)))
        surf.blit(img, rect)
        self.draw_hp(surf, cam)

class EnemyHero(Moving):
    __slots__=("think_t")
    def __init__(self, pos):
        super().__init__(pos, 22, 520, RED, ENEMY_SPEED, "EnemyHero")
        self.think_t=0.0
    def _pick_new_goal(self, world):
        for _ in range(12):
            dst = Vec(RNG.uniform(60, world.ww-60), RNG.uniform(60, world.wh-60))
            path = world.find_path(self.pos, dst, self.r)
            if path: self.set_path(path); return
        self.set_path(None); self.dest=None
    def update(self, dt, world):
        self.think_t -= dt
        if self.think_t<=0 or self.dest is None or (self.path is None and RNG.random()<0.02):
            self.think_t = RNG.uniform(0.8, 1.6)
            self._pick_new_goal(world)
        for s in world.specials:
            if isinstance(s, Hook) and s.alive and s.owner.team!=self.team and s.vel.length_squared()>0:
                to_me = self.pos - s.pos
                if to_me.length() < 420 and to_me.normalize().dot(s.vel.normalize()) > 0.82:
                    perp = Vec(-s.vel.y, s.vel.x)
                    if perp.length_squared()>0:
                        perp = perp.normalize()
                        evade = self.pos + perp*260
                        path = world.find_path(self.pos, evade, self.r)
                        if path: self.set_path(path)
                    break
        self.move_direct(dt, world)
    def draw(self, surf, cam):
        p = self.pos - cam.pos
        pygame.draw.circle(surf, COL["red"], (int(p.x), int(p.y)), self.r)
        pygame.draw.circle(surf, COL["white"], (int(p.x), int(p.y)), self.r, 2)
        self.draw_hp(surf, cam, color_override=COL["enemyhp"])

class Bullet:
    __slots__=("pos","vel","r","dmg","team","ttl","alive","color","pierce")
    def __init__(self, pos, dirv, speed, r, dmg, team, ttl=1.6, pierce=0, color=None):
        self.pos=Vec(pos)
        self.vel=Vec(dirv).normalize()*speed if dirv.length_squared()>0 else Vec(0,0)
        self.r=r; self.dmg=dmg; self.team=team; self.ttl=ttl; self.pierce=pierce
        self.alive=True; self.color=color or COL["bolt"]
    def update(self, dt, world):
        if not self.alive: return
        self.pos += self.vel*dt; self.ttl -= dt
        if self.ttl<=0: self.alive=False
        if not (0<=self.pos.x<=world.ww and 0<=self.pos.y<=world.wh): self.alive=False
    def draw(self, surf, cam):
        if not self.alive: return
        p = self.pos - cam.pos
        pygame.draw.circle(surf, self.color, (int(p.x), int(p.y)), self.r)

class Lightning(Bullet):
    def __init__(self, pos, dirv, team):
        super().__init__(pos, dirv, W_SPEED, r=5, dmg=0, team=team, ttl=W_TTL, color=COL["w"])
    def draw(self, surf, cam):
        start = self.pos - self.vel*0.06
        end = self.pos
        a = start - cam.pos; b = end - cam.pos
        segs = 8
        pts = [a]
        d = (b - a)
        if d.length_squared() < 1:
            pygame.draw.circle(surf, self.color, (int(b.x), int(b.y)), 3)
            return
        u = d / segs
        perp = Vec(-u.y, u.x)
        for i in range(1, segs):
            t = i/segs
            wob = math.sin(t*20 + time.perf_counter()*18.0) * 4
            pts.append(a + u*i + perp*wob)
        pts.append(b)
        for i in range(len(pts)-1):
            p0, p1 = pts[i], pts[i+1]
            pygame.draw.line(surf, self.color, (int(p0.x),int(p0.y)), (int(p1.x),int(p1.y)), 2)

class Hook(Bullet):
    __slots__=("owner","hit","phase","impact_pos","max_ttl","dmg_hero","dmg_minion","slow_dur","slow_factor")
    def __init__(self, owner, dirv):
        super().__init__(owner.pos + owner.facing*owner.r, dirv, speed=HOOK_SPEED, r=7, dmg=0,
                         team=owner.team, ttl=HOOK_TTL, color=COL["q"])
        self.owner = owner; self.hit = None; self.phase = 0.0
        self.impact_pos = None; self.max_ttl = self.ttl
        self.dmg_hero = 70; self.dmg_minion = 45
        self.slow_dur = 1.2; self.slow_factor = 0.75
    def update(self, dt, world):
        if not self.alive: return
        self.phase += dt*9.0
        if self.impact_pos is None:
            prev = Vec(self.pos)
            super().update(dt, world)
            if not self.alive: return
            for e in list(world.enemies(self.team)):
                if not e.alive: continue
                if self.pos.distance_to(e.pos) <= (self.r + e.r):
                    self.hit = e; self.impact_pos = Vec(self.pos)
                    world.hooks_landed += 1
                    if isinstance(e, (RangedMinion, MeleeMinion)):
                        e.take(self.dmg_minion); self.owner.cds["Q"] = 0.0
                    elif isinstance(e, EnemyHero):
                        e.take(self.dmg_hero); e.stun_until = time.perf_counter() + 1.0
                        to_owner = self.owner.pos - e.pos
                        if to_owner.length_squared()>0:
                            e.vel = to_owner.normalize()*380; e.knock_until = time.perf_counter() + 0.25
                        e.add_slow(self.slow_dur, self.slow_factor)
                        self.owner.add_slow(self.slow_dur, self.slow_factor)
                    self.ttl = 0.18; break
            if self.impact_pos is None and world._blocked_point(self.pos.x, self.pos.y):
                dirn = (self.pos - prev); u = dirn.normalize() if dirn.length_squared()>0 else Vec(1,0)
                p = Vec(self.pos)
                for _ in range(40):
                    if not world._blocked_point(p.x, p.y): break
                    p -= u*2.0
                self.impact_pos = Vec(p); self.ttl = 0.18
                self.owner.start_grapple(world, p)
        else:
            self.ttl -= dt
            if self.ttl <= 0: self.alive = False
    def draw(self, surf, cam):
        head_world = self.impact_pos if self.impact_pos is not None else self.pos
        p_head = head_world - cam.pos
        pygame.draw.circle(surf, self.color, (int(p_head.x), int(p_head.y)), self.r)
        base = self.owner.pos - cam.pos
        d = (p_head - base); length = d.length()
        if length <= 1: return
        dirn = d / length; perp = Vec(-dirn.y, dirn.x)
        seg_len = 22; n = max(1, int(length // seg_len)); t = self.phase; prev = base
        for i in range(1, n+1):
            x = min(i * seg_len, length)
            wob = math.sin(t + i*0.9) * 6
            pt = base + dirn*x + perp*wob
            pygame.draw.line(surf, COL["q_web"], (int(prev.x), int(prev.y)), (int(pt.x), int(pt.y)), 2)
            if i % 3 == 0:
                wing = perp * (wob*0.7)
                pygame.draw.line(surf, COL["q_web"], (int(pt.x), int(pt.y)),
                                 (int(pt.x + wing.x), int(pt.y + wing.y)), 1)
                pygame.draw.line(surf, COL["q_web"], (int(pt.x), int(pt.y)),
                                 (int(pt.x - wing.x), int(pt.y - wing.y)), 1)
            prev = pt
        pygame.draw.line(surf, COL["q_web"], (int(prev.x), int(prev.y)), (int(p_head.x), int(p_head.y)), 2)

class FlashFX:
    __slots__=("pos","ttl","radius")
    def __init__(self, pos):
        self.pos = Vec(pos); self.ttl = FLASH_FX_TIME; self.radius = 6
    def update(self, dt):
        self.ttl -= dt; self.radius += 160*dt
    def alive(self): return self.ttl > 0
    def draw(self, surf, cam):
        p = self.pos - cam.pos
        pygame.draw.circle(surf, COL["white"], (int(p.x), int(p.y)), int(self.radius), 2)

class MovePingFX:
    __slots__=("pos","ttl","r")
    def __init__(self, pos):
        self.pos = Vec(pos); self.ttl = 0.35; self.r = 3
    def update(self, dt):
        self.ttl -= dt; self.r = min(10, self.r + 60*dt)
    def alive(self): return self.ttl>0
    def draw(self, surf, cam):
        p = self.pos - cam.pos
        pygame.draw.circle(surf, (200,240,255), (int(p.x),int(p.y)), int(self.r), 2)

class CometFX:
    __slots__=("pos","vel","ttl","end")
    def __init__(self, start, end):
        self.pos = Vec(start)
        d = end - start
        L = max(1.0, d.length())
        self.vel = d / (0.12)
        self.ttl = 0.12
        self.end = Vec(end)
    def update(self, dt):
        self.ttl -= dt
        self.pos += self.vel*dt
    def alive(self): return self.ttl>0
    def draw(self, surf, cam):
        p = self.pos - cam.pos
        tail = p - Vec(self.vel).normalize()*10
        pygame.draw.line(surf, (255,200,120), (int(tail.x),int(tail.y)), (int(p.x),int(p.y)), 3)
        pygame.draw.circle(surf, (255,160,60), (int(p.x),int(p.y)), 3)

MeteorShower
# ------------------------------ World ------------------------------
class World:
    def __init__(self, bg_surface, collision_surface):
        self.bg0 = bg_surface.convert(); self.bg=None
        self.collision = collision_surface.convert_alpha() if collision_surface else None
        self.ww, self.wh = self.bg0.get_width(), self.bg0.get_height()
        self.bullets=[]; self.specials=[]; self.effects=[]
        self.minions=[]; self.turrets=[]; self.bases=[]
        self.spawn_timer={BLUE:0.0, RED:0.0}
        self.hooks_landed = 0
        self.preview_active=False; self.preview_last=0.0; self.preview_dir=Vec(1,0)
        self.block_mask = None
        if self.collision:
            self.block_mask = pygame.mask.from_threshold(self.collision, (255,255,255,255), (12,12,12,255))
        self.grid_w = max(1, self.ww // GRID_SIZE)
        self.grid_h = max(1, self.wh // GRID_SIZE)
        self.grid = None
        self._build_grid()
        self._place()
        self.spawn_btn = pygame.Rect(12, 12, 150, 28)
    def _blocked_point(self, x, y):
        if self.block_mask is None: return False
        if x < 0 or y < 0 or x >= self.ww or y >= self.wh: return True
        return self.block_mask.get_at((int(x), int(y))) != 0
    def walkable(self, pos, r):
        if self._blocked_point(pos.x, pos.y): return False
        k = r*0.7071
        for dx,dy in [(r,0),(-r,0),(0,r),(0,-r),(k,k),(-k,k),(k,-k),(-k,-k)]:
            if self._blocked_point(pos.x+dx, self.pos.y+dy): return False
        return True
    def walkable(self, pos, r):
        if self._blocked_point(pos.x, pos.y): return False
        k = r*0.7071
        for dx,dy in [(r,0),(-r,0),(0,r),(0,-r),(k,k),(-k,k),(k,-k),(-k,-k)]:
            if self._blocked_point(pos.x+dx, pos.y+dy): return False
        return True
    def first_wall_segment(self, start, dir_unit, max_dist):
        step = 3.0; p = Vec(start); last_free = Vec(start); dist = 0.0
        while dist <= max_dist:
            p += dir_unit*step; dist += step
            if self._blocked_point(p.x, p.y):
                before = Vec(last_free)
                q = Vec(p); blocked = 0.0
                while blocked <= max_dist and self._blocked_point(q.x, q.y):
                    q += dir_unit*step; blocked += step
                after = Vec(q)
                return True, before, after, blocked
            else:
                last_free = Vec(p)
        return False, Vec(last_free), Vec(last_free), 0.0
    def _build_grid(self):
        r = 16
        self.grid = [[True for _ in range(self.grid_h)] for _ in range(self.grid_w)]
        for gx in range(self.grid_w):
            for gy in range(self.grid_h):
                cx = gx*GRID_SIZE + GRID_SIZE//2
                cy = gy*GRID_SIZE + GRID_SIZE//2
                self.grid[gx][gy] = self.walkable(Vec(cx,cy), r)
    def _inb(self,gx,gy): return 0<=gx<self.grid_w and 0<=gy<self.grid_h
    def _heur(self,a,b): return abs(a[0]-b[0]) + abs(a[1]-b[1])
    def _neighbors(self,gx,gy):
        dirs4 = [(1,0),(-1,0),(0,1),(0,-1)]
        if not ALLOW_DIAGONAL: return [(gx+dx,gy+dy) for dx,dy in dirs4 if self._inb(gx+dx,gy+dy)]
        dirs8 = dirs4 + [(1,1),(1,-1),(-1,1),(-1,-1)]
        res=[]
        for dx,dy in dirs8:
            nx,ny=gx+dx,gy+dy
            if not self._inb(nx,ny): continue
            if not self.grid[nx][ny]: continue
            if dx!=0 and dy!=0:
                if not(self.grid[gx+dx][gy] and self.grid[gx][gy+dy]): continue
            res.append((nx,ny))
        return res
    def _pt_to_cell(self, p): return (int(p.x)//GRID_SIZE, int(p.y)//GRID_SIZE)
    def _cell_center(self, c): return Vec(c[0]*GRID_SIZE + GRID_SIZE//2, c[1]*GRID_SIZE + GRID_SIZE//2)
    def _closest_walkable_cell(self, c):
        gx,gy=c
        if self._inb(gx,gy) and self.grid[gx][gy]: return (gx,gy)
        for rad in range(1, max(self.grid_w,self.grid_h)):
            for dx in range(-rad,rad+1):
                for dy in (-rad,rad):
                    nx,ny=gx+dx,gy+dy
                    if self._inb(nx,ny) and self.grid[nx][ny]: return (nx,ny)
            for dy in range(-rad+1,rad):
                for dx in (-rad,rad):
                    nx,ny=gx+dx,gy+dy
                    if self._inb(nx,ny) and self.grid[nx][ny]: return (nx,ny)
        return None
    def _los_clear(self, a, b, r):
        d = b - a; L = d.length()
        if L==0: return True
        step = max(4, r*0.6); n = int(L//step); u = d.normalize(); p = Vec(a)
        for _ in range(n):
            p += u*step
            if not self.walkable(p, r): return False
        return self.walkable(b, r)
    def _string_pull(self, pts, r):
        if not pts or len(pts)<=2: return pts
        res=[pts[0]]
        for j in range(2,len(pts)):
            if not self._los_clear(res[-1], pts[j], r):
                res.append(pts[j-1])
        res.append(pts[-1])
        return res
    def find_path(self, start, goal, radius):
        if self._los_clear(start, goal, radius): return [goal]
        s = self._closest_walkable_cell(self._pt_to_cell(start))
        g = self._closest_walkable_cell(self._pt_to_cell(goal))
        if s is None or g is None: return None
        openh=[]; heapq.heappush(openh,(0,s))
        came={s: None}; gscore={s:0}
        while openh:
            _,cur=heapq.heappop(openh)
            if cur==g: break
            for nb in self._neighbors(*cur):
                tentative = gscore[cur] + (1.4142 if nb[0]!=cur[0] and nb[1]!=cur[1] else 1.0)
                if tentative < gscore.get(nb, 1e9):
                    came[nb]=cur; gscore[nb]=tentative
                    f = tentative + self._heur(nb,g)
                    heapq.heappush(openh,(f,nb))
        if g not in came: return None
        path_cells=[]; cur=g
        while cur: path_cells.append(cur); cur=came[cur]
        path_cells.reverse()
        pts=[self._cell_center(c) for c in path_cells]
        pts=self._string_pull(pts, radius)
        pts[-1]=goal
        return pts
    def _detect_turret_dots(self):
        if self.collision is None: return None
        w,h = self.collision.get_size()
        px = pygame.PixelArray(self.collision)
        step = 2
        best_blue=(-1,None); best_red=(-1,None)
        for y in range(0,h,step):
            for x in range(0,w,step):
                c = self.collision.unmap_rgb(px[x,y]); r,g,b = c.r,c.g,c.b
                if r>240 and g>240 and b>240: continue
                blue_score = b - max(r,g)
                red_score  = r - max(g,b)
                if b>150 and blue_score>best_blue[0]: best_blue=(blue_score, Vec(x,y))
                if r>150 and red_score>best_red[0]:  best_red=(red_score,  Vec(x,y))
        del px
        return (best_blue[1], best_red[1])
    def _nearest_walkable(self, pos, radius, max_r=160):
        if pos is None: return None
        if self.walkable(pos, radius): return Vec(pos)
        for rad in range(2, int(max_r)+1, 2):
            for dx in (-rad,0,rad):
                for dy in (-rad,0,rad):
                    p = Vec(pos.x+dx, pos.y+dy)
                    if self.walkable(p, radius): return p
        return Vec(pos)
    def _place(self):
        blue_c, red_c = self._detect_turret_dots()
        if blue_c is None or red_c is None:
            blue_c = Vec(self.ww*0.18, self.wh*0.62)
            red_c  = Vec(self.ww*0.78, self.wh*0.32)
        blue_c = self._nearest_walkable(blue_c, 20) or Vec(self.ww*0.18, self.wh*0.62)
        red_c  = self._nearest_walkable(red_c, 20)  or Vec(self.ww*0.78, self.wh*0.32)
        if blue_c.distance_to(red_c) < 120:
            blue_c = Vec(self.ww*0.18, self.wh*0.62)
            red_c  = Vec(self.ww*0.78, self.wh*0.32)
        self.turrets = [Turret(blue_c, BLUE), Turret(red_c, RED)]
        self.bases = [Entity(blue_c+Vec(-70,0), 26, 800, BLUE, "BlueBase"),
                      Entity(red_c+Vec(70,0), 26, 800, RED, "RedBase")]
        (base_move, base_attack), (blue_move, blue_attack) = load_animations()
        self.hero = Hero(blue_c + Vec(80,0), BLUE, base_move, base_attack); self.hero.world_ref=self
        self.enemy = EnemyHero(red_c - Vec(80,0))
        self.m_frames = {RED:(base_move, base_attack), BLUE:(blue_move, blue_attack)}
        self.spawn_timer={BLUE:0.0, RED:0.0}
    def enemies(self, team):
        pools = (self.minions, [self.enemy, self.hero], self.turrets, self.bases)
        for arr in pools:
            for e in arr:
                if e and e.alive and e.team != team:
                    yield e
    def allies(self, team):
        pools = (self.minions, [self.enemy, self.hero], self.turrets, self.bases)
        for arr in pools:
            for e in arr:
                if e and e.alive and e.team == team:
                    yield e
    def pick_unit(self, world_pos, radius_px=20):
        cand = []
        for e in self.minions + self.turrets + [self.enemy, self.hero] + self.bases:
            if not e or not e.alive: continue
            if e.pos.distance_to(world_pos) <= e.r + radius_px:
                cand.append((e.pos.distance_to(world_pos), e))
        cand.sort(key=lambda x:x[0])
        return cand[0][1] if cand else None
    def find_target(self, pos, team, rng):
        rng2 = rng*rng
        best=None; dmin=1e18
        for e in self.enemies(team):
            dx = pos.x - e.pos.x; dy = pos.y - e.pos.y
            d2 = dx*dx + dy*dy
            if d2 <= rng2 and d2 < dmin:
                best=e; dmin=d2
        return best
    def units_in_circle(self, team, center, radius):
        for e in self.enemies(team):
            if e.pos.distance_to(center) <= radius + e.r:
                yield e
    def spawn_bullet(self, pos, dirv, speed, r, dmg, team, ttl=1.6, color=None):
        self.bullets.append(Bullet(pos, dirv, speed, r, dmg, team, ttl=ttl, color=color))
    def spawn_lightning(self, pos, dirv):
        self.bullets.append(Lightning(pos, dirv, self.hero.team))
    def fire_hook(self, owner):
        dirv = owner.facing if owner.facing.length_squared()>0 else Vec(1,0)
        self.specials.append(Hook(owner, dirv)); self.preview_active = False
    def set_hook_preview(self, owner):
        self.preview_active = True; self.preview_last = 0.0
        self.preview_dir = owner.facing if owner.facing.length_squared()>0 else Vec(1,0)
    def cancel_preview(self): self.preview_active = False
    def spawn_flash_fx(self, pos): self.effects.append(FlashFX(pos))
    def spawn_move_ping(self, pos): self.effects.append(MovePingFX(pos))
    def spawn_meteor_shower(self, center, radius, duration):
        self.specials.append(MeteorShower(center, radius, duration, team=self.hero.team))
    def _spawn_wave_for(self, team):
        if len(self.minions) >= MAX_MINIONS: return
        start_t = self.turrets[0] if team==BLUE else self.turrets[1]
        goal_t  = self.turrets[1] if team==BLUE else self.turrets[0]
        base = start_t.pos; goal = goal_t.pos
        spread = [Vec(-18,-14),Vec(-18,14),Vec(-36,0),Vec(18,-14),Vec(18,14),Vec(36,0)]
        fm = self.m_frames[team]
        for i in range(RANGED_PER_WAVE):
            p = self._nearest_walkable(base + spread[i%len(spread)], 10)
            self.minions.append(RangedMinion(p, team, goal, fm))
        for i in range(MELEE_PER_WAVE):
            p = self._nearest_walkable(base + spread[(i+3)%len(spread)], 12)
            self.minions.append(MeleeMinion(p, team, goal, fm))

    def _is_alive(obj):
        v = getattr(obj, "alive", True)
        return v() if callable(v) else bool(v)

    def update(self, dt, keys, mouse_world):
        for t in (BLUE, RED):
            self.spawn_timer[t]-=dt
            if self.spawn_timer[t]<=0:
                self.spawn_timer[t]=WAVE_COOLDOWN
                self._spawn_wave_for(t)
        self.enemy.update(dt, self)
        for t in self.turrets: t.update(dt, self)
        for m in self.minions: m.update(dt, self)
        self.hero.update(dt, keys, mouse_world)
        for b in self.bullets:
            b.update(dt, self)
            if not b.alive: continue
            for e in list(self.enemies(b.team)):
                if not e.alive: continue
                if b.pos.distance_to(e.pos) <= (b.r + e.r):
                    if isinstance(b, Lightning):
                        if isinstance(e, (RangedMinion, MeleeMinion)): e.take(W_DMG_MINION)
                        elif isinstance(e, EnemyHero): e.take(W_DMG_HERO)
                    else:
                        if isinstance(e, (Hero, EnemyHero)) and hasattr(e, "receive"):
                            e.receive(b.dmg)
                        else:
                            e.take(b.dmg)
                    b.alive=False; break
        # keep only alive bullets
        self.bullets = [x for x in self.bullets if x.alive]

        def _is_alive(obj):
            v = getattr(obj, "alive", True)
            return v() if callable(v) else bool(v)

        # update specials (MeteorShower et al.) and keep the ones still alive
        # update specials (MeteorShower, Hook, etc.) and keep the ones still alive
        for s in list(self.specials):
            s.update(dt, self)
        self.specials = [s for s in self.specials if _is_alive(s)]

        for fx in self.effects: fx.update(dt)
        self.effects=[fx for fx in self.effects if fx.alive()]
        self.minions=[m for m in self.minions if m.alive]
        self.turrets=[t for t in self.turrets if t.alive]
        if self.preview_active and mouse_world is not None:
            now = time.perf_counter()
            if now - self.preview_last >= PREVIEW_REFRESH:
                d = mouse_world - self.hero.pos
                self.preview_dir = d.normalize() if d.length_squared()>0 else Vec(1,0)
                self.preview_last = now
    def draw_preview(self, screen, cam):
        if not self.preview_active: return
        start = self.hero.pos - cam.pos
        end = start + self.preview_dir * (HOOK_SPEED * HOOK_TTL)
        seg = 18; total = max(1, int((end - start).length() // seg)); prev = start
        for i in range(1, total+1):
            t = i/total; p = start.lerp(end, t)
            pygame.draw.line(screen, (200,255,255), (int(prev.x),int(prev.y)), (int(p.x),int(p.y)), 1)
            if i % 3 == 0:
                off = (end-start)
                if off.length_squared()>0:
                    off = off.normalize(); perp = Vec(-off.y, off.x) * 6
                    pygame.draw.line(screen, (200,255,255), (int(p.x),int(p.y)),
                                     (int(p.x+perp.x), int(p.y+perp.y)), 1)
                    pygame.draw.line(screen, (200,255,255), (int(p.x),int(p.y)),
                                     (int(p.x-perp.x), int(p.y-perp.y)), 1)
            prev = p
        pygame.draw.circle(screen, (200,255,255), (int(end.x), int(end.y)), 5, 1)
    def draw(self, screen, cam, font):
        if self.bg is None: self.bg = self.bg0
        rect = pygame.Rect(int(cam.pos.x), int(cam.pos.y), cam.w, cam.h)
        screen.blit(self.bg, (0,0), rect)
        for b in self.bases:
            p=b.pos-cam.pos
            pygame.draw.rect(screen, COL["blue"] if b.team==BLUE else COL["red"],
                             pygame.Rect(int(p.x-b.r),int(p.y-b.r),int(b.r*2),int(b.r*2)), border_radius=6)
            b.draw_hp(screen, cam)
        for t in self.turrets: t.draw(screen, cam)
        for m in self.minions: m.draw(screen, cam)
        self.enemy.draw(screen, cam)
        self.hero.draw(screen, cam)
        for b in self.bullets: b.draw(screen, cam)
        for s in self.specials:
            if isinstance(s, MeteorShower): s.draw(screen, cam)
            else: s.draw(screen, cam)
        for fx in self.effects: fx.draw(screen, cam)
        self.draw_preview(screen, cam)
        x0,y0=16, WIN_H-56
        pygame.draw.rect(screen, COL["hpbg"], (x0-2, y0-2, 260+4, 14))
        hp_pct = self.hero.hp/self.hero.hpmax
        pygame.draw.rect(screen, COL["hpok"] if hp_pct>=0.35 else COL["hplo"], (x0, y0, int(260*hp_pct), 10))
        font(screen, f"HP {int(self.hero.hp)}/{self.hero.hpmax}", x0, y0-20, COL["white"])
        q = self.hero.cds["Q"]; w=self.hero.cds["W"]; r=self.hero.cds["R"]
        hint = "RMB=A* (click unit to attack-move) | Q hook | W lightning | R meteors | D flash | S stop"
        font(screen, f"Q:{'Rdy' if q<=0 else f'{q:0.1f}s'}  "
                     f"W:{'Rdy' if w<=0 else f'{w:0.1f}s'}  "
                     f"R:{'Rdy' if r<=0 else f'{r:0.1f}s'}  Hooks:{self.hooks_landed}  {hint}",
             x0+300, WIN_H-60, COL["q"])
        pygame.draw.rect(screen, (40,40,40), self.spawn_btn, border_radius=6)
        pygame.draw.rect(screen, (180,220,255), self.spawn_btn, 2, border_radius=6)
        font(screen, "Spawn Both", self.spawn_btn.x+16, self.spawn_btn.y+6, (220,240,255))

# ------------------------------ App ------------------------------
def make_text():
    f = pygame.font.SysFont("consolas,dejavusansmono,menlo", 18)
    def draw(surface, text, x, y, color):
        img = f.render(text, True, color); surface.blit(img, (x,y))
    return draw

def main():
    pygame.init()
    screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
    global WIN_W, WIN_H
    WIN_W, WIN_H = screen.get_size()
    pygame.display.set_caption(
        "Thresh Hook — W Lightning, R Meteors (eclipse), spawn button, tiny RMB marker, attack-move")
    clock = pygame.time.Clock()
    font = make_text()
    bg0 = load_map_image().convert()
    cmask = load_collision_image()
    if cmask: cmask = cmask.convert_alpha()

    world = World(bg0, cmask)
    cam = Camera(WIN_W, WIN_H, world.ww, world.wh)
    paused=False; running=True
    last = time.perf_counter()

    while running:
        now = time.perf_counter()
        dt = min(0.05, now - last); last = now

        for ev in pygame.event.get():
            if ev.type==pygame.QUIT: running=False
            elif ev.type==pygame.KEYDOWN:
                if ev.key==pygame.K_ESCAPE: running=False
                if ev.key==pygame.K_p: paused = not paused
                if ev.key==pygame.K_q:
                    mods = pygame.key.get_mods()
                    if mods & pygame.KMOD_SHIFT:
                        world.set_hook_preview(world.hero)
                    else:
                        world.hero.cast_hook()
                if ev.key==pygame.K_w:
                    world.hero.cast_w()
                if ev.key==pygame.K_r:
                    mx,my = pygame.mouse.get_pos()
                    world.hero.cast_r(Vec(mx,my)+cam.pos)
                if ev.key==pygame.K_d:
                    mx,my = pygame.mouse.get_pos()
                    world.hero.cast_flash(Vec(mx,my)+cam.pos)
                if ev.key==pygame.K_s:
                    world.hero.set_path(None); world.hero.dest=None; world.hero.vel.update(0,0); world.hero.atk_target=None
            elif ev.type==pygame.MOUSEBUTTONDOWN:
                mx,my = pygame.mouse.get_pos()
                world_pos = Vec(mx,my) + cam.pos
                if ev.button == 1:
                    if world.spawn_btn.collidepoint(mx,my):
                        world._spawn_wave_for(BLUE); world._spawn_wave_for(RED)
                if ev.button == 3:
                    unit = world.pick_unit(world_pos, radius_px=18)
                    if unit and unit.team != world.hero.team:
                        world.hero.atk_target = unit
                        p = world.find_path(world.hero.pos, unit.pos, world.hero.r)
                        world.hero.set_path(p)
                    else:
                        world.hero.atk_target = None
                        path = world.find_path(world.hero.pos, world_pos, world.hero.r)
                        world.hero.set_path(path)
                        world.spawn_move_ping(world_pos)
                    world.cancel_preview()

        keys = pygame.key.get_pressed()
        mx,my = pygame.mouse.get_pos()
        mouse_world = Vec(mx,my) + cam.pos

        if not paused:
            world.update(dt, keys, mouse_world)

        cam.center_on(world.hero.pos)
        world.draw(screen, cam, font)

        pygame.display.flip()
        clock.tick(FPS)

    pygame.quit(); return 0

if __name__=="__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print("Fatal error:", e)
        pygame.quit(); sys.exit(1)
