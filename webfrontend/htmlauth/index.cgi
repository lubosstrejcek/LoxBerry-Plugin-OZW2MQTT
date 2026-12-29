#!/usr/bin/perl
# OZW2MQTT – settings and status page (LoxBerry plugin)
use strict;
use warnings;
use utf8;
use CGI;
use JSON;
use IPC::Open3;
use LoxBerry::System;
use LoxBerry::Web;

my $cgi     = CGI->new;
my $cfgfile = "$lbpconfigdir/ozw2mqtt.json";
my $state   = "$lbpdatadir/state.json";
my $legfile = "$lbpdatadir/legionella.json";
my $logfile = "$lbplogdir/ozw2mqtt.log";
my $daemon  = "$lbpbindir/ozw2mqtt.py";
my $lang    = lblanguage() || 'en';
$lang = 'en' unless $lang =~ /^(de|cs)$/;

my %T = (
  en => { status => 'Status', running => 'Bridge running', stopped => 'Bridge not running (no update for over 5 min)', last => 'Last poll',
          ozw => 'OZW672', ok => 'OK', err => 'not reachable', resolved => 'Datapoints found', values => 'Published values',
          nostate => 'No data yet – fill in the OZW672 settings.', settings => 'OZW672 and MQTT', enabled => 'Enabled',
          host => 'OZW672 address', proto => 'Protocol', user => 'User', pass => 'Password', device => 'Bus device',
          keep => 'leave empty to keep the stored value', set => 'stored', none => 'not set',
          interval => 'Poll interval (s)', full => 'Republish all every N polls', topic => 'MQTT base topic',
          mqtt_hint => 'MQTT broker and Miniserver login are taken from the LoxBerry settings.', loglevel => 'Log level',
          control => 'Heating circuit mode from Loxone', c_en => 'Write the mode the Loxone block asks for', c_dry => 'Dry run (log only, never write)',
          c_ms => 'Miniserver (LoxBerry number)', c_uuid => 'UUID of the Loxone block', c_out => 'Block output',
          c_uuid_hint => 'Formula returning 3 comfort, 0 protection, 1 automatic', c_stable => 'Value stable for (s)',
          c_hold => 'Protection only after (s) without demand', c_min => 'Min. time between writes (s)', c_max => 'Max. writes per day',
          c_fb => 'Fallback after (s) without Loxone', c_fbv => 'Fallback mode', leg => 'Legionella boost',
          l_en => 'Raise the max. flow temperature once a week', l_day => 'Day', l_from => 'From (h)', l_to => 'To (h)',
          l_boost => 'Boost (°C)', l_normal => 'Normal (°C)', l_last => 'Last check', dhw => 'Hot-water guard', d_en => 'Raise the max. flow temperature while the tank sensor is too cold', d_ms => 'Miniserver (LoxBerry number)', d_uuid => 'UUID of the Loxone temperature', d_low => 'Raise below (°C)', d_high => 'Back to normal from (°C)', d_value => 'Raised value (°C)', d_min => 'Min. time between changes (s)', d_max => 'Max. changes per day', d_hint => 'Unreadable sensor = raised value. The weekly legionella window takes precedence.', d_tank => 'UUID of the heating tank top (optional)', d_ton => 'Heating tank: charge below (°C)', d_toff => 'Heating tank: stop from (°C)', d_minf => 'Also raise the min. flow temperature TO1 (floor for the heating curve)', d_minn => 'Min. flow normal (°C)', d_minr => 'Min. flow raised (°C, max. 60)', k_guard => 'Also during the hot-water guard', cmf => 'Comfort setpoint during boost', k_en => 'Raise the comfort setpoint TO1 while the legionella window or the hot-water guard is active', k_normal => 'Normal (°C)', k_raised => 'Raised (°C)', k_hint => 'The max. flow temperature is only a ceiling; in mild weather the heating curve asks for less. A higher comfort setpoint shifts the curve up so the ceiling is reached. Range 19-35 °C. The normal value overwrites manual changes.',
          days => ['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'],
          dps => 'Datapoints (JSON)', dps_hint => '"key": {"path": "<menu>/<datapoint>", "topic": "...", "type": "numeric|enum|code|text"} – paths as in the OZW menu (use Discover).',
          badjson => 'Datapoints are not valid JSON – not saved.', save => 'Save',
          saved => 'Saved. The service restarts with the new settings within about 20 seconds.',
          tools => 'Tools', read => 'Read all datapoints now', discover => 'Discover datapoints (takes a minute)', legnow => 'Run legionella check now',
          log => 'Log (last 40 lines)',
          help => 'Topics are published retained under the base topic and relayed to the Miniserver by the MQTT Gateway (subscription <base>/#).' },
  de => { status => 'Status', running => 'Bridge läuft', stopped => 'Bridge läuft nicht (seit über 5 min keine Daten)', last => 'Letzte Abfrage',
          ozw => 'OZW672', ok => 'OK', err => 'nicht erreichbar', resolved => 'Gefundene Datenpunkte', values => 'Gesendete Werte',
          nostate => 'Noch keine Daten – OZW672-Einstellungen ausfüllen.', settings => 'OZW672 und MQTT', enabled => 'Aktiv',
          host => 'OZW672-Adresse', proto => 'Protokoll', user => 'Benutzer', pass => 'Passwort', device => 'Busgerät',
          keep => 'leer lassen = gespeicherter Wert bleibt', set => 'gespeichert', none => 'nicht gesetzt',
          interval => 'Abfrageintervall (s)', full => 'Alles neu senden alle N Abfragen', topic => 'MQTT Basis-Topic',
          mqtt_hint => 'MQTT-Broker und Miniserver-Login kommen aus den LoxBerry-Einstellungen.', loglevel => 'Loglevel',
          control => 'Betriebsart des Heizkreises von Loxone', c_en => 'Von Loxone angeforderte Betriebsart schreiben', c_dry => 'Testmodus (nur loggen, nie schreiben)',
          c_ms => 'Miniserver (LoxBerry-Nummer)', c_uuid => 'UUID des Loxone-Bausteins', c_out => 'Ausgang des Bausteins',
          c_uuid_hint => 'Formel mit 3 Komfort, 0 Schutz, 1 Automatik', c_stable => 'Wert stabil seit (s)',
          c_hold => 'Schutz erst nach (s) ohne Bedarf', c_min => 'Min. Abstand zwischen Schreibvorgängen (s)', c_max => 'Max. Schreibvorgänge pro Tag',
          c_fb => 'Rückfall nach (s) ohne Loxone', c_fbv => 'Rückfall-Betriebsart', leg => 'Legionellenschaltung',
          l_en => 'Einmal pro Woche die max. Vorlauftemperatur anheben', l_day => 'Tag', l_from => 'Von (h)', l_to => 'Bis (h)',
          l_boost => 'Anhebung (°C)', l_normal => 'Normal (°C)', l_last => 'Letzte Prüfung', dhw => 'Warmwasser-Schutz', d_en => 'Max. Vorlauftemperatur anheben, solange der Speicherfühler zu kalt ist', d_ms => 'Miniserver (LoxBerry-Nummer)', d_uuid => 'UUID der Loxone-Temperatur', d_low => 'Anheben unter (°C)', d_high => 'Zurück auf normal ab (°C)', d_value => 'Angehobener Wert (°C)', d_min => 'Min. Abstand zwischen Wechseln (s)', d_max => 'Max. Wechsel pro Tag', d_hint => 'Fühler nicht lesbar = angehobener Wert. Das Legionellenfenster hat Vorrang.', d_tank => 'UUID Pufferspeicher oben (optional)', d_ton => 'Puffer: laden unter (°C)', d_toff => 'Puffer: stopp ab (°C)', d_minf => 'Auch die min. Vorlauftemperatur HK1 anheben (Untergrenze der Heizkurve)', d_minn => 'Min. Vorlauf normal (°C)', d_minr => 'Min. Vorlauf angehoben (°C, max. 60)', k_guard => 'Auch beim Warmwasser-Schutz', cmf => 'Komfortsollwert während der Anhebung', k_en => 'Komfortsollwert HK1 anheben, solange das Legionellenfenster oder der Warmwasser-Schutz aktiv ist', k_normal => 'Normal (°C)', k_raised => 'Angehoben (°C)', k_hint => 'Die max. Vorlauftemperatur ist nur eine Obergrenze; bei mildem Wetter fordert die Heizkurve weniger. Ein höherer Komfortsollwert verschiebt die Kurve nach oben. Bereich 19-35 °C. Der Normalwert überschreibt manuelle Änderungen.',
          days => ['Montag','Dienstag','Mittwoch','Donnerstag','Freitag','Samstag','Sonntag'],
          dps => 'Datenpunkte (JSON)', dps_hint => '"key": {"path": "<Menü>/<Datenpunkt>", "topic": "...", "type": "numeric|enum|code|text"} – Pfade wie im OZW-Menü (Suche nutzen).',
          badjson => 'Datenpunkte sind kein gültiges JSON – nicht gespeichert.', save => 'Speichern',
          saved => 'Gespeichert. Der Dienst startet in etwa 20 Sekunden mit den neuen Einstellungen neu.',
          tools => 'Werkzeuge', read => 'Alle Datenpunkte jetzt lesen', discover => 'Datenpunkte suchen (dauert eine Minute)', legnow => 'Legionellenprüfung jetzt ausführen',
          log => 'Log (letzte 40 Zeilen)',
          help => 'Die Topics werden retained unter dem Basis-Topic gesendet und vom MQTT Gateway an den Miniserver weitergegeben (Subscription <Basis>/#).' },
  cs => { status => 'Stav', running => 'Most běží', stopped => 'Most neběží (přes 5 min žádná data)', last => 'Poslední dotaz',
          ozw => 'OZW672', ok => 'OK', err => 'nedostupné', resolved => 'Nalezené datové body', values => 'Odeslané hodnoty',
          nostate => 'Zatím žádná data – vyplň nastavení OZW672.', settings => 'OZW672 a MQTT', enabled => 'Zapnuto',
          host => 'Adresa OZW672', proto => 'Protokol', user => 'Uživatel', pass => 'Heslo', device => 'Zařízení na sběrnici',
          keep => 'prázdné = ponechat uloženou hodnotu', set => 'uloženo', none => 'není nastaveno',
          interval => 'Interval dotazů (s)', full => 'Vše znovu poslat každých N dotazů', topic => 'Základní MQTT topic',
          mqtt_hint => 'MQTT broker a přihlášení do Miniserveru se berou z nastavení LoxBerry.', loglevel => 'Úroveň logu',
          control => 'Druh provozu topného okruhu z Loxone', c_en => 'Zapisovat druh provozu, který chce blok v Loxone', c_dry => 'Zkušební režim (jen logovat, nezapisovat)',
          c_ms => 'Miniserver (číslo v LoxBerry)', c_uuid => 'UUID bloku v Loxone', c_out => 'Výstup bloku',
          c_uuid_hint => 'Formula vracející 3 komfort, 0 ochrana, 1 automat', c_stable => 'Hodnota stálá aspoň (s)',
          c_hold => 'Ochranný až po (s) bez požadavku', c_min => 'Min. odstup zápisů (s)', c_max => 'Max. zápisů za den',
          c_fb => 'Záložní režim po (s) bez Loxone', c_fbv => 'Záložní druh provozu', leg => 'Ochrana proti legionele',
          l_en => 'Jednou týdně zvýšit max. teplotu náběhu', l_day => 'Den', l_from => 'Od (h)', l_to => 'Do (h)',
          l_boost => 'Zvýšení (°C)', l_normal => 'Normálně (°C)', l_last => 'Poslední kontrola', dhw => 'Pojistka teplé vody', d_en => 'Zvýšit max. teplotu náběhu, dokud je čidlo v nádrži studené', d_ms => 'Miniserver (číslo v LoxBerry)', d_uuid => 'UUID teploty v Loxone', d_low => 'Zvýšit pod (°C)', d_high => 'Zpět na normál od (°C)', d_value => 'Zvýšená hodnota (°C)', d_min => 'Min. doba mezi změnami (s)', d_max => 'Max. změn za den', d_hint => 'Nečitelné čidlo = zvýšená hodnota. Týdenní okno legionely má přednost.', d_tank => 'UUID topné nádrže nahoře (volitelné)', d_ton => 'Topná nádrž: nabíjet pod (°C)', d_toff => 'Topná nádrž: stop od (°C)', d_minf => 'Zvýšit i min. teplotu náběhu TO1 (spodní mez křivky)', d_minn => 'Min. náběh normálně (°C)', d_minr => 'Min. náběh zvýšený (°C, max. 60)', k_guard => 'I při pojistce teplé vody', cmf => 'Komfortní teplota při zvýšení', k_en => 'Zvýšit komfortní žádanou TO1, dokud běží okno legionely nebo pojistka teplé vody', k_normal => 'Normálně (°C)', k_raised => 'Zvýšená (°C)', k_hint => 'Max. teplota náběhu je jen strop, v mírném počasí chce křivka méně. Vyšší komfortní žádaná posune křivku nahoru, aby strop dosáhla. Rozsah 19–35 °C. Normální hodnota přepíše ruční změnu.',
          days => ['pondělí','úterý','středa','čtvrtek','pátek','sobota','neděle'],
          dps => 'Datové body (JSON)', dps_hint => '"klíč": {"path": "<menu>/<datový bod>", "topic": "...", "type": "numeric|enum|code|text"} – cesty jako v menu OZW (použij Vyhledat).',
          badjson => 'Datové body nejsou platný JSON – neuloženo.', save => 'Uložit',
          saved => 'Uloženo. Služba se asi do 20 sekund spustí znovu s novým nastavením.',
          tools => 'Nástroje', read => 'Přečíst všechny datové body', discover => 'Vyhledat datové body (trvá minutu)', legnow => 'Spustit kontrolu legionely',
          log => 'Log (posledních 40 řádků)',
          help => 'Topicy se posílají jako retained pod základním topicem a MQTT Gateway je předává do Miniserveru (odběr <základ>/#).' },
);
my $t = $T{$lang};
my %MODES = (0 => 'Protection / Schutz / Ochranný', 1 => 'Automatic / Automatik / Automatický', 3 => 'Comfort / Komfort / Komfortní');

sub esc { my $s = shift // ''; $s =~ s/&/&amp;/g; $s =~ s/</&lt;/g; $s =~ s/>/&gt;/g; $s =~ s/"/&quot;/g; return $s; }

sub read_json {
  my $f = shift;
  return {} unless -e $f;
  open(my $fh, '<:raw', $f) or return {};
  local $/; my $c = <$fh>; close $fh;
  my $d = eval { decode_json($c) };
  return $d || {};
}

sub run_daemon {
  my ($arg) = @_;
  my ($in, $out);
  my $pid = eval { open3($in, $out, undef, '/usr/bin/python3', $daemon, $arg) };
  return "ERROR: cannot run $daemon" unless $pid;
  close $in;
  local $/; my $res = <$out> // '';
  waitpid($pid, 0);
  $res =~ s/^\s+|\s+$//g;
  return $res;
}

sub num { my ($v, $min, $max, $def) = @_; $v = $def unless defined $v && $v =~ /^-?\d+(\.\d+)?$/; $v = $min if $v < $min; $v = $max if $v > $max; return $v + 0; }

my $cfg = read_json($cfgfile);
$cfg->{$_} ||= {} for qw(ozw672 mqtt poll control legionella dhw comfort datapoints);
$cfg->{control}{loxone} ||= {};
my ($msg, $msgcls, $toolout) = ('', 'ok', '');
my $action = ($cgi->request_method // '') eq 'POST' ? ($cgi->param('action') // '') : '';
my $p = sub { my $v = $cgi->param(shift) // ''; $v =~ s/^\s+|\s+$//g; return $v; };

if ($action eq 'save') {
  my %new = %$cfg;
  my $dps = eval { JSON->new->relaxed->decode($cgi->param('datapoints') // '{}') };
  if (!$dps || ref($dps) ne 'HASH') {
    ($msg, $msgcls) = ($t->{badjson}, 'bad');
  } else {
    $new{datapoints} = $dps;
    $new{enabled} = $cgi->param('enabled') ? JSON::true : JSON::false;
    my %o = %{ $cfg->{ozw672} };
    ($o{host} = $p->('host')) =~ s/[^A-Za-z0-9.:\-\[\]]//g;
    $o{protocol} = $p->('protocol') eq 'http' ? 'http' : 'https';
    $o{username} = $p->('username') || 'Administrator';
    my $pw = $cgi->param('password') // ''; $o{password} = $pw if $pw ne '';
    ($o{device} = $p->('device') || 'LMS15') =~ s/[^A-Za-z0-9_\-]//g;
    $new{ozw672} = \%o;
    $new{poll} = { interval => num($p->('interval'), 20, 3600, 60), full_publish_every => num($p->('full'), 1, 100, 5) };
    my %m = %{ $cfg->{mqtt} };
    (my $tp = $p->('topic') || 'heating/brotje') =~ s/[^A-Za-z0-9_\/-]//g; $tp =~ s{^/+|/+$}{}g; $tp ||= 'heating/brotje';
    $m{base_topic} = $tp;
    $new{mqtt} = \%m;
    $new{loglevel} = num($p->('loglevel'), 3, 7, 6);
    my %c = %{ $cfg->{control} };
    $c{enabled} = $cgi->param('c_en') ? JSON::true : JSON::false;
    $c{dry_run} = $cgi->param('c_dry') ? JSON::true : JSON::false;
    $c{stable_for} = num($p->('c_stable'), 0, 86400, 600);
    $c{hold} = { '0' => num($p->('c_hold'), 0, 86400, 7200) };
    $c{min_interval} = num($p->('c_min'), 600, 86400, 1800);
    $c{max_per_day} = num($p->('c_max'), 1, 20, 8);
    $c{fallback_after} = num($p->('c_fb'), 600, 604800, 10800);
    $c{fallback_value} = ($p->('c_fbv') =~ /^(0|1|3)$/) ? $p->('c_fbv') + 0 : 1;
    my %lx = %{ $cfg->{control}{loxone} };
    $lx{miniserver} = num($p->('c_ms'), 1, 9, 1);
    ($lx{uuid} = $p->('c_uuid')) =~ s/[^0-9a-fA-F\-]//g;
    ($lx{output} = $p->('c_out') || 'R') =~ s/[^A-Za-z0-9_]//g;
    $c{loxone} = \%lx;
    $new{control} = \%c;
    $new{legionella} = { enabled => ($cgi->param('l_en') ? JSON::true : JSON::false), weekday => num($p->('l_day'), 0, 6, 6),
                         start_hour => num($p->('l_from'), 0, 23, 13), end_hour => num($p->('l_to'), 1, 24, 17),
                         boost => num($p->('l_boost'), 40, 85, 70), normal => num($p->('l_normal'), 30, 85, 60) };
    (my $duuid = $p->('d_uuid')) =~ s/[^0-9a-fA-F\-]//g;
    (my $tuuid = $p->('d_tank')) =~ s/[^0-9a-fA-F\-]//g;
    $new{dhw} = { %{ $cfg->{dhw} }, enabled => ($cgi->param('d_en') ? JSON::true : JSON::false), miniserver => num($p->('d_ms'), 1, 9, 1),
                  uuid => $duuid, low => num($p->('d_low'), 20, 80, 43), high => num($p->('d_high'), 20, 85, 48),
                  value => num($p->('d_value'), 30, 85, 60), min_interval => num($p->('d_min'), 0, 86400, 7200),
                  max_per_day => num($p->('d_max'), 1, 48, 6), min_flow => ($cgi->param('d_minf') ? JSON::true : JSON::false),
                  min_normal => num($p->('d_minn'), 8, 60, 25), min_raised => num($p->('d_minr'), 8, 60, 60),
                  tank_uuid => $tuuid, tank_on => num($p->('d_ton'), 20, 80, 55), tank_off => num($p->('d_toff'), 20, 85, 59) };
    $new{comfort} = { %{ $cfg->{comfort} }, enabled => ($cgi->param('k_en') ? JSON::true : JSON::false),
                      normal => num($p->('k_normal'), 19, 35, 22), raised => num($p->('k_raised'), 19, 35, 28),
                      on_guard => ($cgi->param('k_guard') ? JSON::true : JSON::false) };
    my $tmp = "$cfgfile.tmp";
    if (open(my $fh, '>:raw', $tmp)) {
      print $fh JSON->new->pretty->canonical->encode(\%new);
      close $fh; chmod 0600, $tmp; rename $tmp, $cfgfile; $cfg = \%new;
      if (open(my $sf, '>', "$lbpconfigdir/mqtt_subscriptions.cfg")) { print $sf "$tp/#\n"; close $sf; }
      $msg = $t->{saved};
    } else {
      ($msg, $msgcls) = ("ERROR: cannot write $cfgfile", 'bad');
    }
  }
} elsif ($action eq 'read') {
  $toolout = run_daemon('--read');
} elsif ($action eq 'discover') {
  $toolout = run_daemon('--discover');
} elsif ($action eq 'legionella') {
  $toolout = run_daemon('--legionella');
}

my $st  = read_json($state);
my $leg = read_json($legfile);
my ($o, $c, $lx, $l, $d, $k) = ($cfg->{ozw672}, $cfg->{control}, $cfg->{control}{loxone}, $cfg->{legionella}, $cfg->{dhw}, $cfg->{comfort});
my $base = $cfg->{mqtt}{base_topic} || 'heating/brotje';

LoxBerry::Web::lbheader('OZW2MQTT', 'https://github.com/lubosstrejcek/LoxBerry-Plugin-OZW2MQTT', '');
binmode STDOUT, ':encoding(UTF-8)';   # our texts are Perl strings (use utf8)
print qq{<style>.tf td{padding:4px 8px;vertical-align:top}.tf th{text-align:left;padding:4px 8px}.ok{color:#2a7}.bad{color:#c33}.hint{color:#777;font-size:0.85em}</style>\n};
print qq{<p class="$msgcls"><b>} . esc($msg) . qq{</b></p>\n} if $msg;

# --- status
print '<h2>' . esc($t->{status}) . "</h2>\n";
if (!%$st) {
  print '<p>' . esc($t->{nostate}) . "</p>\n";
} else {
  my $age = time() - ((stat($state))[9] // 0);
  my $run = $age < 300;
  my $v = $st->{values} || {};
  print qq{<table class="tf">
<tr><td colspan="2" class="} . ($run ? 'ok' : 'bad') . '">' . esc($run ? $t->{running} : $t->{stopped}) . qq{</td></tr>
<tr><td>$t->{last}</td><td>} . esc($st->{time}) . qq{</td></tr>
<tr><td>$t->{ozw}</td><td class="} . ($st->{ok} ? 'ok' : 'bad') . '">' . esc($st->{ok} ? $t->{ok} : $t->{err}) . qq{</td></tr>
<tr><td>$t->{resolved}</td><td>} . esc(($st->{resolved} // 0) . ' / ' . ($st->{total} // 0)) . qq{</td></tr>
};
  if ($c->{enabled}) {
    my $ct = $c->{topic} || 'control/hc1_mode';
    print '<tr><td>' . esc($t->{control}) . '</td><td>' . esc(join(' · ', map { "$_: " . ($v->{"$ct/$_"} // '–') } qw(requested boiler source writes_24h last_write))) . ($c->{dry_run} ? ' <b>(dry run)</b>' : '') . "</td></tr>\n";
  }
  print '<tr><td>' . esc($t->{leg}) . '</td><td>' . esc(($leg->{time} // '–') . ' ' . ($leg->{result} // '')) . "</td></tr>\n" if $l->{enabled};
  print qq{</table>\n<h3>} . esc($t->{values}) . qq{</h3>\n<table class="tf"><tr><th>Topic</th><th>Value</th></tr>\n};
  for my $k (sort keys %$v) { print '<tr><td>' . esc("$base/$k") . '</td><td>' . esc($v->{$k}) . "</td></tr>\n"; }
  print "</table>\n";
}

# --- settings
my $chk = sub { return $_[0] ? ' checked' : ''; };
my $sel = sub { my ($a, $b) = @_; return (defined $a && "$a" eq "$b") ? ' selected' : ''; };
my $row = sub { my ($label, $html, $hint) = @_; return "<tr><td>" . esc($label) . "</td><td>$html" . ($hint ? ' <span class="hint">' . esc($hint) . '</span>' : '') . "</td></tr>\n"; };
my $in  = sub { my ($n, $v, $w) = @_; return qq{<input type="text" name="$n" value="} . esc($v) . qq{" size="} . ($w || 12) . qq{" data-role="none">}; };
my $dps = JSON->new->pretty->canonical->encode($cfg->{datapoints} || {});
my $days = join('', map { qq{<option value="$_"} . $sel->($l->{weekday} // 6, $_) . '>' . esc($t->{days}[$_]) . '</option>' } 0 .. 6);
my $fbv = join('', map { qq{<option value="$_"} . $sel->($c->{fallback_value} // 1, $_) . '>' . esc("$_ – $MODES{$_}") . '</option>' } (1, 0, 3));

print '<h2>' . esc($t->{settings}) . qq{</h2>
<form method="post" data-ajax="false"><input type="hidden" name="action" value="save">
<p class="hint">} . esc($t->{mqtt_hint}) . qq{</p>
<table class="tf">}
. $row->($t->{enabled}, qq{<input type="checkbox" name="enabled" value="1"} . $chk->($cfg->{enabled} // 1) . ' data-role="none">')
. $row->($t->{host}, $in->('host', $o->{host}, 20))
. $row->($t->{proto}, qq{<select name="protocol" data-role="none"><option value="https"} . $sel->($o->{protocol}, 'https') . qq{>https</option><option value="http"} . $sel->($o->{protocol}, 'http') . '>http</option></select>')
. $row->($t->{user}, $in->('username', $o->{username} // 'Administrator', 20))
. $row->($t->{pass}, qq{<input type="password" name="password" value="" autocomplete="new-password" size="20" data-role="none">}, '(' . (($o->{password} // '') ne '' ? $t->{set} : $t->{none}) . ' – ' . $t->{keep} . ')')
. $row->($t->{device}, $in->('device', $o->{device} // 'LMS15', 10))
. $row->($t->{interval}, $in->('interval', $cfg->{poll}{interval} // 60, 6))
. $row->($t->{full}, $in->('full', $cfg->{poll}{full_publish_every} // 5, 6))
. $row->($t->{topic}, $in->('topic', $base, 24))
. $row->($t->{loglevel}, qq{<select name="loglevel" data-role="none">} . join('', map { qq{<option value="$_->[0]"} . $sel->($cfg->{loglevel} // 6, $_->[0]) . ">$_->[0] $_->[1]</option>" } ([3,'error'],[4,'warning'],[6,'info'],[7,'debug'])) . '</select>')
. qq{</table>
<h2>} . esc($t->{control}) . qq{</h2><table class="tf">}
. $row->($t->{c_en}, qq{<input type="checkbox" name="c_en" value="1"} . $chk->($c->{enabled}) . ' data-role="none">')
. $row->($t->{c_dry}, qq{<input type="checkbox" name="c_dry" value="1"} . $chk->($c->{dry_run}) . ' data-role="none">')
. $row->($t->{c_ms}, $in->('c_ms', $lx->{miniserver} // 1, 3))
. $row->($t->{c_uuid}, $in->('c_uuid', $lx->{uuid}, 40), $t->{c_uuid_hint})
. $row->($t->{c_out}, $in->('c_out', $lx->{output} // 'R', 4))
. $row->($t->{c_stable}, $in->('c_stable', $c->{stable_for} // 600, 7))
. $row->($t->{c_hold}, $in->('c_hold', ($c->{hold} || {})->{0} // 7200, 7))
. $row->($t->{c_min}, $in->('c_min', $c->{min_interval} // 1800, 7))
. $row->($t->{c_max}, $in->('c_max', $c->{max_per_day} // 8, 4))
. $row->($t->{c_fb}, $in->('c_fb', $c->{fallback_after} // 10800, 7))
. $row->($t->{c_fbv}, qq{<select name="c_fbv" data-role="none">$fbv</select>})
. qq{</table>
<h2>} . esc($t->{leg}) . qq{</h2><table class="tf">}
. $row->($t->{l_en}, qq{<input type="checkbox" name="l_en" value="1"} . $chk->($l->{enabled}) . ' data-role="none">')
. $row->($t->{l_day}, qq{<select name="l_day" data-role="none">$days</select>})
. $row->($t->{l_from}, $in->('l_from', $l->{start_hour} // 13, 3))
. $row->($t->{l_to}, $in->('l_to', $l->{end_hour} // 17, 3))
. $row->($t->{l_boost}, $in->('l_boost', $l->{boost} // 70, 4))
. $row->($t->{l_normal}, $in->('l_normal', $l->{normal} // 60, 4))
. qq{</table>
<h2>} . esc($t->{dhw}) . qq{</h2><p class="hint">} . esc($t->{d_hint}) . qq{</p><table class="tf">}
. $row->($t->{d_en}, qq{<input type="checkbox" name="d_en" value="1"} . $chk->($d->{enabled}) . ' data-role="none">')
. $row->($t->{d_ms}, $in->('d_ms', $d->{miniserver} // 1, 3))
. $row->($t->{d_uuid}, $in->('d_uuid', $d->{uuid}, 40))
. $row->($t->{d_low}, $in->('d_low', $d->{low} // 43, 4))
. $row->($t->{d_high}, $in->('d_high', $d->{high} // 48, 4))
. $row->($t->{d_value}, $in->('d_value', $d->{value} // 60, 4))
. $row->($t->{d_min}, $in->('d_min', $d->{min_interval} // 7200, 7))
. $row->($t->{d_max}, $in->('d_max', $d->{max_per_day} // 6, 4))
. $row->($t->{d_tank}, $in->('d_tank', $d->{tank_uuid}, 40))
. $row->($t->{d_ton}, $in->('d_ton', $d->{tank_on} // 55, 4))
. $row->($t->{d_toff}, $in->('d_toff', $d->{tank_off} // 59, 4))
. $row->($t->{d_minf}, qq{<input type="checkbox" name="d_minf" value="1"} . $chk->($d->{min_flow}) . ' data-role="none">')
. $row->($t->{d_minn}, $in->('d_minn', $d->{min_normal} // 25, 4))
. $row->($t->{d_minr}, $in->('d_minr', $d->{min_raised} // 60, 4))
. qq{</table>
<h2>} . esc($t->{cmf}) . qq{</h2><p class="hint">} . esc($t->{k_hint}) . qq{</p><table class="tf">}
. $row->($t->{k_en}, qq{<input type="checkbox" name="k_en" value="1"} . $chk->($k->{enabled}) . ' data-role="none">')
. $row->($t->{k_normal}, $in->('k_normal', $k->{normal} // 22, 4))
. $row->($t->{k_raised}, $in->('k_raised', $k->{raised} // 28, 4))
. $row->($t->{k_guard}, qq{<input type="checkbox" name="k_guard" value="1"} . $chk->($k->{on_guard} // 1) . ' data-role="none">')
. qq{</table>
<h2>} . esc($t->{dps}) . qq{</h2><p class="hint">} . esc($t->{dps_hint}) . qq{</p>
<textarea name="datapoints" rows="16" style="width:100%;font-family:monospace;font-size:0.85em" data-role="none">} . esc($dps) . qq{</textarea>
<p><button type="submit" data-role="none">} . esc($t->{save}) . qq{</button></p></form>
<h2>} . esc($t->{tools}) . qq{</h2><p class="hint">} . esc($t->{help}) . qq{</p>
};
for my $a (['read', $t->{read}], ['discover', $t->{discover}], ['legionella', $t->{legnow}]) {
  print qq{<form method="post" data-ajax="false" style="display:inline-block;margin-right:8px"><input type="hidden" name="action" value="$a->[0]"><button type="submit" data-role="none">} . esc($a->[1]) . "</button></form>\n";
}
print qq{<pre style="font-size:0.8em;white-space:pre-wrap">} . esc($toolout) . "</pre>\n" if $toolout ne '';

print '<h2>' . esc($t->{log}) . "</h2>\n<pre style=\"font-size:0.8em;white-space:pre-wrap\">";
if (open(my $lf, '<:encoding(UTF-8)', $logfile)) {
  my @lines = <$lf>; close $lf;
  @lines = @lines[-40 .. -1] if @lines > 40;
  print esc(join('', @lines));
}
print "</pre>\n";
binmode STDOUT, ':raw';
LoxBerry::Web::lbfooter();
