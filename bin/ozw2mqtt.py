#!/usr/bin/env python3
"""OZW2MQTT – LoxBerry plugin: Siemens OZW672 web server (e.g. Brötje, Siemens Albatros LMS boilers) → MQTT → Loxone.

Service mode (systemd): polls the configured OZW672 datapoints and publishes them retained to MQTT; optionally
writes the heating circuit operating mode that a Loxone block asks for (rate-limited, with fallback) and runs a
weekly legionella boost by raising the maximum flow temperature for a few hours.

CLI (used by the plugin page):  --read  one-shot read of all datapoints
                                --discover  list every datapoint of the OZW menu tree
                                --legionella  run one legionella check now
Config: $LBHOMEDIR/config/plugins/ozw2mqtt/ozw2mqtt.json (0600). MQTT and Miniserver credentials default to the
LoxBerry settings (general.json), so no password has to be stored twice.
"""
import datetime, json, logging, logging.handlers, os, sys, threading

LBHOME = os.environ.get('LBHOMEDIR', '/opt/loxberry')
PLUGIN = 'ozw2mqtt'
VERSION = '0.1.1'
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


def legionella_step(cfg, now=None):
    """Raise the max flow temperature during the weekly window, keep the normal value otherwise.
    Writes only when the boiler value differs (two writes a week). Returns a one-line result."""
    L = cfg.get('legionella') or {}
    if not L.get('enabled'):
        return 'disabled'
    now = now or datetime.datetime.now()
    boost, normal = float(L.get('boost', 70)), float(L.get('normal', 60))
    inside = now.weekday() == int(L.get('weekday', 6)) and int(L.get('start_hour', 13)) <= now.hour < int(L.get('end_hour', 17))
    want = boost if inside else normal
    path = ((cfg.get('datapoints') or {}).get('hc1_flow_max') or {}).get('path') or FLOW_MAX_PATH
    c = ozw_client(cfg)
    c.login()
    dp = c.resolve_paths([path], (cfg.get('ozw672') or {}).get('device', 'LMS15')).get(path)
    if not dp:
        res = f'ERROR datapoint not found: {path}'
    else:
        cur = _value(c.read_datapoint(dp))
        if abs(cur - want) < 0.5:
            res = f'ok {cur:g} °C ({"boost" if inside else "normal"})'
        else:
            c.set_write_allowlist({dp})
            r = c.write_datapoint(dp, 'Numeric', str(int(want)))
            c.set_write_allowlist(set())
            res = f'max flow {cur:g} -> {want:g} °C, success {r.get("Result", {}).get("Success")}, read back {_value(c.read_datapoint(dp)):g}'
    st = {'time': now.strftime('%Y-%m-%d %H:%M:%S'), 'result': res}
    try:
        with open(f'{PDATA}/legionella.json', 'w', encoding='utf-8') as f:
            json.dump(st, f, ensure_ascii=False)
    except OSError:
        pass
    return res


def legionella_loop(stop):
    while not stop.is_set():
        try:
            cfg = load_cfg()
            res = legionella_step(cfg)
            if res != 'disabled' and not res.startswith('ok'):
                log.info('legionella: %s', res)
        except Exception as exc:  # noqa: BLE001 – never stop the bridge
            log.warning('legionella: %s', exc)
        stop.wait(1800)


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
