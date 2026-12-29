#!/usr/bin/env python3
"""OZW2MQTT – LoxBerry plugin: Siemens OZW672 web server (e.g. Brötje, Siemens Albatros LMS boilers) → MQTT → Loxone.

Service mode (systemd): polls the configured OZW672 datapoints and publishes them retained to MQTT; optionally
writes the heating circuit operating mode that a Loxone block asks for (rate-limited, with fallback) and runs a
weekly legionella boost by raising the maximum flow temperature for a few hours, and a hot-water guard that raises it
while a Loxone tank sensor reads too cold (so the boiler can run at a lower, condensing temperature otherwise).
The max flow temperature is only a ceiling: in mild weather the heating curve asks for less. So the guard can also
raise the minimum flow temperature (a floor the curve cannot go below, max. 60 °C on the LMS15), and the comfort
setpoint can be raised while the window (and optionally the guard) is active, so the curve reaches the ceiling.

CLI (used by the plugin page):  --read  one-shot read of all datapoints
                                --discover  list every datapoint of the OZW menu tree
                                --legionella  run one legionella check now
Config: $LBHOMEDIR/config/plugins/ozw2mqtt/ozw2mqtt.json (0600). MQTT and Miniserver credentials default to the
LoxBerry settings (general.json), so no password has to be stored twice.
"""
import datetime, json, logging, logging.handlers, os, re, sys, threading, time

LBHOME = os.environ.get('LBHOMEDIR', '/opt/loxberry')
PLUGIN = 'ozw2mqtt'
VERSION = '0.1.6'
PCONFIG = f'{LBHOME}/config/plugins/{PLUGIN}'
PDATA = f'{LBHOME}/data/plugins/{PLUGIN}'
PLOG = f'{LBHOME}/log/plugins/{PLUGIN}'
CFGFILE = f'{PCONFIG}/{PLUGIN}.json'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ozw672_bridge import main as bridge          # noqa: E402
from ozw672_bridge.config import Config            # noqa: E402
from ozw672_bridge.ozw_client import OzwClient     # noqa: E402

log = logging.getLogger(PLUGIN)
FLOW_MAX_PATH = 'Topný okruh 1/Maximální žádaná teplota náběhu TO1'
COMFORT_PATH = 'Topný okruh 1/Komfortní žádaná teplota TO1'
FLOW_MIN_PATH = 'Topný okruh 1/Minimální žádaná teplota náběhu TO1'


def load_cfg():
    with open(CFGFILE, encoding='utf-8') as f:
        return json.load(f)


def general():
    try:
        with open(f'{LBHOME}/config/system/general.json', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def bridge_config(cfg):
    """Plugin config → the bridge's config dict (fills MQTT / Miniserver credentials from LoxBerry)."""
    g = general()
    m = dict(cfg.get('mqtt') or {})
    gm = g.get('Mqtt', {})
    if not m.get('host'):
        m.update(host=gm.get('Brokerhost', 'localhost'), port=int(gm.get('Brokerport') or 1883),
                 username=gm.get('Brokeruser', ''), password=gm.get('Brokerpass', ''))
    base = (m.get('base_topic') or 'heating/brotje').strip('/')
    m.update(base_topic=base, client_id=m.get('client_id') or PLUGIN, availability_topic=f'{base}/bridge/status',
             availability_payloads=['1', '0'], qos=int(m.get('qos', 1)), retain=True)
    ozw = dict(cfg.get('ozw672') or {})
    ozw['read_only'] = True                     # writes only through control / legionella allowlists
    ctl = dict(cfg.get('control') or {})
    if ctl:
        lx = dict(ctl.get('loxone') or {})
        ms = g.get('Miniserver', {}).get(str(lx.get('miniserver', 1)), {})
        if not lx.get('url') and ms.get('Ipaddress'):
            tr = ms.get('Transport') or ('https' if str(ms.get('Preferhttps')) == '1' else 'http')
            port = ms.get('Porthttps') if tr == 'https' else ms.get('Port')
            dflt = '443' if tr == 'https' else '80'
            lx['url'] = f"{tr}://{ms['Ipaddress']}" + (f':{port}' if port and str(port) != dflt else '')
        if not lx.get('username'):
            lx['username'], lx['password'] = ms.get('Admin_raw', ''), ms.get('Pass_raw', '')
        ctl['loxone'] = lx
        ctl['state_file'] = f'{PDATA}/control_state.json'
        ctl.setdefault('topic', 'control/hc1_mode')
    return {'log_level': {3: 'ERROR', 4: 'WARNING', 6: 'INFO', 7: 'DEBUG'}.get(int(cfg.get('loglevel', 6)), 'INFO'),
            'state_file': f'{PDATA}/state.json', 'ozw672': ozw, 'mqtt': m, 'poll': cfg.get('poll') or {},
            'datapoints': cfg.get('datapoints') or {}, 'control': ctl if ctl.get('enabled') else {}}


def ozw_client(cfg):
    o = cfg.get('ozw672') or {}
    return OzwClient(host=o['host'], username=o.get('username') or 'Administrator', password=o.get('password', ''),
                     protocol=o.get('protocol', 'http'), timeout=int(o.get('timeout', 15)),
                     retries=int(o.get('retries', 3)), read_only=True)


# --- legionella boost --------------------------------------------------------------------------------------------
def _value(data):
    d = data.get('Data', data) if isinstance(data, dict) else {}
    return float(str(d.get('Value')).strip())


def miniserver_conn(no=1):
    """URL and login of a Miniserver from the LoxBerry settings."""
    ms = general().get('Miniserver', {}).get(str(no), {})
    tr = ms.get('Transport') or ('https' if str(ms.get('Preferhttps')) == '1' else 'http')
    port = ms.get('Porthttps') if tr == 'https' else ms.get('Port')
    dflt = '443' if tr == 'https' else '80'
    url = f"{tr}://{ms.get('Ipaddress', '')}" + (f':{port}' if port and str(port) != dflt else '')
    return url, ms.get('Admin_raw', ''), ms.get('Pass_raw', '')


def loxone_state(no, uuid, timeout=10):
    """Value of a Loxone object (e.g. a 1-Wire temperature) via jdev/sps/io/<uuid>/state, as float."""
    import requests, urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    url, user, pw = miniserver_conn(no)
    r = requests.get(f"{url}/jdev/sps/io/{uuid}/state", auth=(user, pw), timeout=timeout, verify=False)
    r.raise_for_status()
    ll = r.json().get('LL', {})
    if str(ll.get('Code')) != '200':
        raise ValueError(f"Loxone answered {ll.get('Code')}")
    m = re.search(r'-?\d+(?:\.\d+)?', str(ll.get('value', '')))
    if not m:
        raise ValueError(f"no number in {ll.get('value')!r}")
    return float(m.group())


def dhw_decide(D, temp, st, now_ts):
    """Hot-water guard with hysteresis: boost below `low`, back to normal at `high`. State changes are limited to
    max_per_day and spaced min_interval apart; an unreadable sensor always boosts (fail warm). Returns (boost, why)."""
    low, high = float(D.get('low', 43)), float(D.get('high', 48))
    min_iv, max_day = int(D.get('min_interval', 7200)), int(D.get('max_per_day', 6))
    cur = bool(st.get('boost'))
    changes = [t for t in st.get('changes', []) if now_ts - t < 86400]
    st['changes'] = changes
    if temp is None:
        want, why = True, 'sensor unreadable'
    elif cur:
        want, why = temp < high, f'{temp:g} °C, boost until {high:g}'
    else:
        want, why = temp < low, f'{temp:g} °C, boost below {low:g}'
    if want != cur and temp is not None:
        if changes and now_ts - changes[-1] < min_iv:
            return cur, why + ' (held: min interval)'
        if len(changes) >= max_day:
            return cur, why + ' (held: max per day)'
    if want != cur:
        changes.append(now_ts)
    st['boost'] = want
    return want, why


def tank_gate(D, st, dboost, why):
    """The boiler only heats the heating (buffer) tank; the hot-water tank is charged from it by a pump. So a cold
    hot-water tank raises the flow temperature only while the heating tank top is not hot enough: on below
    tank_on, off from tank_off (hysteresis in st['tank_charge']). An unreadable tank sensor leaves the guard as is."""
    try:
        top = loxone_state(D.get('miniserver', 1), D['tank_uuid'])
    except Exception as exc:  # noqa: BLE001
        log.warning('hot-water guard: cannot read heating tank %s: %s', D['tank_uuid'], exc)
        return dboost, why + '; heating tank unreadable'
    on, off = float(D.get('tank_on', 55)), float(D.get('tank_off', 59))
    charging = top < (off if st.get('tank_charge') else on)
    st['tank_charge'], st['tank_top'] = charging, top
    if charging:
        return True, why + f'; heating tank {top:g} °C, charge until {off:g}'
    return False, why + f'; heating tank {top:g} °C hot, pump has to move it'


def legionella_step(cfg, now=None):
    """Raise the max flow temperature during the weekly window; outside it use the hot-water guard value while the
    Loxone tank sensor is too cold, otherwise the normal value. Writes only when the boiler value differs.
    Returns a one-line result."""
    L = cfg.get('legionella') or {}
    D = cfg.get('dhw') or {}
    if not L.get('enabled') and not D.get('enabled'):
        return 'disabled'
    now = now or datetime.datetime.now()
    boost, normal = float(L.get('boost', 70)), float(L.get('normal', 60))
    inside = bool(L.get('enabled')) and now.weekday() == int(L.get('weekday', 6)) \
        and int(L.get('start_hour', 13)) <= now.hour < int(L.get('end_hour', 17))
    want, mode = (boost, 'boost') if inside else (normal, 'normal')
    dhw_note = ''
    if D.get('enabled') and D.get('uuid'):
        try:
            temp = loxone_state(D.get('miniserver', 1), D['uuid'])
        except Exception as exc:  # noqa: BLE001
            temp = None
            log.warning('hot-water guard: cannot read Loxone %s: %s', D['uuid'], exc)
        sfile = f'{PDATA}/dhw_state.json'
        try:
            with open(sfile, encoding='utf-8') as f:
                st = json.load(f)
        except Exception:
            st = {}
        dboost, why = dhw_decide(D, temp, st, int(time.time()))
        if dboost and D.get('tank_uuid'):
            dboost, why = tank_gate(D, st, dboost, why)
        st.update(time=now.strftime('%Y-%m-%d %H:%M:%S'), temp=temp, why=why)
        try:
            with open(sfile, 'w', encoding='utf-8') as f:
                json.dump(st, f)
        except OSError:
            pass
        dhw_note = f'; hot water {why}' + (' -> guard' if dboost else '')
        if dboost and not inside:
            want, mode = max(float(D.get('value', 60)), normal), 'hot-water guard'
    dps = cfg.get('datapoints') or {}
    path = (dps.get('hc1_flow_max') or {}).get('path') or FLOW_MAX_PATH
    C = cfg.get('comfort') or {}
    cpath = (dps.get('hc1_comfort') or {}).get('path') or COMFORT_PATH
    use_min = bool(D.get('enabled')) and bool(D.get('min_flow'))
    mpath = (dps.get('hc1_flow_min') or {}).get('path') or FLOW_MIN_PATH
    raised = mode != 'normal'
    clamp_min = lambda v: min(60.0, max(8.0, float(v)))  # noqa: E731  (LMS15 range of the min flow setpoint)
    min_want = clamp_min(D.get('min_raised', D.get('value', 60)) if raised else D.get('min_normal', 25))
    c = ozw_client(cfg)
    c.login()
    paths = [path] + ([cpath] if C.get('enabled') else []) + ([mpath] if use_min else [])
    ids = c.resolve_paths(paths, (cfg.get('ozw672') or {}).get('device', 'LMS15'))
    dp = ids.get(path)
    if not dp:
        res = f'ERROR datapoint not found: {path}'
    else:
        steps = [('max flow', dp, want)]
        parts = []
        if use_min:
            mdp = ids.get(mpath)
            if not mdp:
                parts.append(f'ERROR datapoint not found: {mpath}')
            elif min_want < _value(c.read_datapoint(mdp)):
                steps.insert(0, ('min flow', mdp, min_want))   # keep min <= max: lower the floor first
            else:
                steps.append(('min flow', mdp, min_want))      # ... and raise it after the ceiling
        parts += [set_numeric(c, d, w, label) for label, d, w in steps]
        res = '; '.join(parts)
        if ' -> ' not in res and 'ERROR' not in res:
            res = 'ok ' + res
        res += f' ({mode}){dhw_note}'
    if C.get('enabled'):
        craise = mode == 'boost' or (mode == 'hot-water guard' and C.get('on_guard', True))
        res += '; ' + comfort_step(c, ids.get(cpath), C, craise)
    st = {'time': now.strftime('%Y-%m-%d %H:%M:%S'), 'result': res}
    try:
        with open(f'{PDATA}/legionella.json', 'w', encoding='utf-8') as f:
            json.dump(st, f, ensure_ascii=False)
    except OSError:
        pass
    return res


def set_numeric(c, dp, want, label):
    """Write a numeric datapoint only when the boiler value differs; returns a short result."""
    cur = _value(c.read_datapoint(dp))
    if abs(cur - want) < 0.25:
        return f'{label} ok {cur:g} °C'
    c.set_write_allowlist({dp})
    r = c.write_datapoint(dp, 'Numeric', f'{want:g}')
    c.set_write_allowlist(set())
    return f'{label} {cur:g} -> {want:g} °C, success {r.get("Result", {}).get("Success")}, ' \
           f'read back {_value(c.read_datapoint(dp)):g}'


def comfort_step(c, dp, C, raised):
    """Comfort setpoint: the raised value while the legionella window (and, with on_guard, the hot-water guard) is
    active, otherwise the normal one. Clamped to the LMS15 range 19-35 °C."""
    if not dp:
        return 'ERROR comfort datapoint not found'
    clamp = lambda v: min(35.0, max(19.0, float(v)))  # noqa: E731
    return set_numeric(c, dp, clamp(C.get('raised', 28)) if raised else clamp(C.get('normal', 22)), 'comfort')


def legionella_loop(stop):
    while not stop.is_set():
        cfg = {}
        try:
            cfg = load_cfg()
            res = legionella_step(cfg)
            if res != 'disabled' and ('success' in res or 'ERROR' in res):   # log writes and errors only
                log.info('legionella: %s', res)
        except Exception as exc:  # noqa: BLE001 – never stop the bridge
            log.warning('legionella: %s', exc)
        stop.wait(600 if (cfg.get('dhw') or {}).get('enabled') else 1800)


# --- service ------------------------------------------------------------------------------------------------------
def setup_logging(cfg, to_file=True):
    level = {3: logging.ERROR, 4: logging.WARNING, 6: logging.INFO, 7: logging.DEBUG}.get(int(cfg.get('loglevel', 6)), logging.INFO)
    root = logging.getLogger()
    root.handlers[:] = []
    root.setLevel(level)
    fmt = logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s')
    h = None
    if to_file:
        try:
            os.makedirs(PLOG, exist_ok=True)
            h = logging.handlers.RotatingFileHandler(f'{PLOG}/{PLUGIN}.log', maxBytes=5 * 1024 * 1024, backupCount=2, encoding='utf-8')
        except OSError as e:   # e.g. log file owned by root – never let logging stop the bridge
            print(f'ozw2mqtt: cannot write {PLOG}/{PLUGIN}.log ({e}); logging to stderr', file=sys.stderr)
    if h is None:
        h = logging.StreamHandler(sys.stdout)
    h.setFormatter(fmt)
    root.addHandler(h)


def watch_config(mtime, stop):
    """Config saved on the plugin page -> stop the bridge; systemd restarts the service with the new settings."""
    while not stop.wait(10):
        try:
            if os.path.getmtime(CFGFILE) != mtime:
                log.info('config changed – restarting')
                bridge._shutdown = True
                stop.set()
        except OSError:
            pass


def service():
    os.makedirs(PDATA, exist_ok=True)
    cfg = load_cfg()
    setup_logging(cfg)
    mtime = os.path.getmtime(CFGFILE)
    stop = threading.Event()
    threading.Thread(target=watch_config, args=(mtime, stop), daemon=True).start()
    if not cfg.get('enabled', True) or not (cfg.get('ozw672') or {}).get('host'):
        log.info('%s %s: disabled or OZW host not set – waiting for settings', PLUGIN, VERSION)
        stop.wait()
        return 0
    log.info('%s %s starting (OZW %s, base topic %s)', PLUGIN, VERSION, cfg['ozw672']['host'],
             (cfg.get('mqtt') or {}).get('base_topic', 'heating/brotje'))
    threading.Thread(target=legionella_loop, args=(stop,), daemon=True).start()
    rc = bridge.cmd_run(Config(data=bridge_config(cfg)))
    stop.set()
    return rc


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ''
    if arg in ('--read', '--discover'):
        cfg = load_cfg()
        setup_logging(cfg, to_file=False)
        c = Config(data=bridge_config(cfg))
        return bridge.cmd_read(c) if arg == '--read' else bridge.cmd_discover(c)
    if arg == '--legionella':
        print(legionella_step(load_cfg()))
        return 0
    if arg == '--version':
        print(VERSION)
        return 0
    return service()


if __name__ == '__main__':
    sys.exit(main())
