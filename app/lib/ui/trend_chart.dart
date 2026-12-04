import 'package:material_ui/material_ui.dart';

import '../core/theme.dart';

/// Day statuses from the API (F10). Each has its own mark AND text, never color alone:
/// terjual = filled dot on the line, nol terkonfirmasi = hollow dot on the baseline,
/// stok habis = square marker + lavender band, hilang = hatched band and a gap in the line (never drawn as zero).
const dayLabels = {
  'terjual': 'Terjual',
  'nol terkonfirmasi': 'Nol terkonfirmasi',
  'stok habis': 'Stok habis',
  'hilang': 'Data hilang (bukan nol)',
};

/// Colour of the forecast line: distinct from the actual (green) and never the only cue (dashed line + hollow dots).
const forecastColor = Tok.brown700;

/// Line chart of daily units. Plain CustomPainter (no chart package). [days] items: {date, status, units}.
/// [forecast] items: {date, units}, drawn dashed with hollow dots after a "hari ini" divider (the day before the first forecast day).
/// The x axis is by date, so unrecorded days between the last actual day and today stay visible as empty space.
class TrendChart extends StatelessWidget {
  const TrendChart({super.key, required this.days, required this.unit, this.forecast = const []});
  final List<Map<String, dynamic>> days;
  final List<Map<String, dynamic>> forecast;
  final String unit;

  @override
  Widget build(BuildContext context) {
    final sold = days.where((d) => d['status'] == 'terjual').length;
    return Semantics(
      label: 'Grafik penjualan harian per $unit, ${days.length} hari: $sold hari terjual'
          '${forecast.isEmpty ? '' : ', ditambah prediksi ${forecast.length} hari ke depan'}. Tabel setara tersedia di bawah.',
      child: ExcludeSemantics(
        child: SizedBox(height: 220, width: double.infinity, child: CustomPaint(painter: _Painter(days, forecast))),
      ),
    );
  }
}

class _Painter extends CustomPainter {
  _Painter(this.days, this.forecast);
  final List<Map<String, dynamic>> days, forecast;

  double? _u(Map<String, dynamic> d) => d['units'] == null ? null : double.tryParse('${d['units']}');

  void _dashed(Canvas canvas, Path path, Paint paint) {
    for (final m in path.computeMetrics()) {
      for (var d = 0.0; d < m.length; d += 9) {
        canvas.drawPath(m.extractPath(d, (d + 5).clamp(0, m.length)), paint);
      }
    }
  }

  @override
  void paint(Canvas canvas, Size size) {
    const left = 34.0, bottom = 22.0, top = 28.0, right = 8.0;
    final w = size.width - left - right, h = size.height - bottom - top;
    var maxV = 1.0;
    for (final d in [...days, ...forecast]) {
      final v = _u(d);
      if (v != null && v > maxV) maxV = v;
    }
    final all = [for (final d in [...days, ...forecast]) DateTime.parse('${d['date']}')];
    final t0 = all.isEmpty ? DateTime(2000) : all.reduce((a, b) => a.isBefore(b) ? a : b);
    final span = all.isEmpty ? 1 : (all.reduce((a, b) => a.isAfter(b) ? a : b).difference(t0).inDays).clamp(1, 100000);
    double xd(String date) => left + w * DateTime.parse(date).difference(t0).inDays / span;
    double y(double v) => top + h - h * v / maxV;
    final grid = Paint()..color = Tok.divider..strokeWidth = 1;
    final tp = TextPainter(textDirection: TextDirection.ltr);
    void label(String s, Offset o, {bool right = false, bool center = false, Color color = Tok.sub}) {
      tp.text = TextSpan(text: s, style: ts(11, FontWeight.w500, color).copyWith(fontFeatures: const [FontFeature.tabularFigures()]));
      tp.layout();
      tp.paint(canvas, right ? Offset(o.dx - tp.width, o.dy) : center ? Offset(o.dx - tp.width / 2, o.dy) : o);
    }

    for (final f in [0.0, .5, 1.0]) {
      final yy = top + h - h * f;
      canvas.drawLine(Offset(left, yy), Offset(size.width - right, yy), grid);
      label(f == 0 ? '0' : (maxV * f).round().toString(), Offset(left - 4, yy - 6), right: true);
    }
    final step = w / span;
    final bandW = step < 6 ? 6.0 : (step > 24 ? 24.0 : step);
    for (final d in days) {
      final s = d['status'];
      final r = Rect.fromLTWH(xd('${d['date']}') - bandW / 2, top, bandW, h);
      if (s == 'stok habis') {
        canvas.drawRect(r, Paint()..color = Tok.mintLine);
        canvas.drawRect(Rect.fromCenter(center: Offset(xd('${d['date']}'), top + h), width: 8, height: 8), Paint()..color = Tok.focus);
      } else if (s == 'hilang') {
        final hp = Paint()..color = Tok.inputLine..strokeWidth = 1;
        canvas.save();
        canvas.clipRect(r);
        for (var k = -h; k < bandW + h; k += 5) {
          canvas.drawLine(Offset(r.left + k, r.bottom), Offset(r.left + k + h, r.top), hp);
        }
        canvas.restore();
      }
    }
    // "hari ini" = the day before the first forecast day
    if (forecast.isNotEmpty && days.isNotEmpty) {
      final tx = xd('${forecast.first['date']}') - step;
      final p = Paint()..color = Tok.inputLine..strokeWidth = 1.2;
      for (var yy = top; yy < top + h; yy += 7) {
        canvas.drawLine(Offset(tx, yy), Offset(tx, (yy + 4).clamp(top, top + h)), p);
      }
      label('hari ini', Offset(tx.clamp(left + 22, size.width - right - 22), 4), center: true, color: Tok.ink);
    }
    // actual: line only across consecutive known days (a gap is a gap, not a zero)
    final line = Paint()..color = Tok.greenText..strokeWidth = 2.5..style = PaintingStyle.stroke..strokeCap = StrokeCap.round;
    Path? path;
    Offset? lastKnown;
    for (var i = 0; i < days.length; i++) {
      final v = _u(days[i]);
      final known = days[i]['status'] == 'terjual' || days[i]['status'] == 'nol terkonfirmasi';
      final adjacent = i > 0 && DateTime.parse('${days[i]['date']}').difference(DateTime.parse('${days[i - 1]['date']}')).inDays == 1;
      if (known && v != null) {
        final o = Offset(xd('${days[i]['date']}'), y(v));
        lastKnown = o;
        if (path == null || !adjacent) {
          if (path != null) canvas.drawPath(path, line);
          path = Path()..moveTo(o.dx, o.dy);
        } else {
          path.lineTo(o.dx, o.dy);
        }
      } else if (path != null) {
        canvas.drawPath(path, line);
        path = null;
        lastKnown = null;
      }
    }
    if (path != null) canvas.drawPath(path, line);
    for (final d in days) {
      final v = _u(d);
      if (v == null) continue;
      final o = Offset(xd('${d['date']}'), y(v));
      if (d['status'] == 'nol terkonfirmasi') {
        canvas.drawCircle(o, 4.5, Paint()..color = Tok.white);
        canvas.drawCircle(o, 4.5, Paint()..color = Tok.greenText..style = PaintingStyle.stroke..strokeWidth = 2);
      } else if (d['status'] == 'terjual') {
        canvas.drawCircle(o, step < 12 ? 2.5 : 4, Paint()..color = Tok.greenText);
      }
    }
    // forecast: dashed line, hollow dots, another colour
    if (forecast.isNotEmpty) {
      final fp = Paint()..color = forecastColor..strokeWidth = 2.5..style = PaintingStyle.stroke..strokeCap = StrokeCap.round;
      final pts = [for (final d in forecast) if (_u(d) != null) Offset(xd('${d['date']}'), y(_u(d)!))];
      final fpath = Path();
      var started = false;
      if (lastKnown != null && pts.isNotEmpty) {
        fpath.moveTo(lastKnown.dx, lastKnown.dy);
        started = true;
      }
      for (final o in pts) {
        if (started) {
          fpath.lineTo(o.dx, o.dy);
        } else {
          fpath.moveTo(o.dx, o.dy);
          started = true;
        }
      }
      _dashed(canvas, fpath, fp);
      for (final o in pts) {
        canvas.drawCircle(o, 4.5, Paint()..color = Tok.white);
        canvas.drawCircle(o, 4.5, Paint()..color = forecastColor..style = PaintingStyle.stroke..strokeWidth = 2);
      }
    }
    if (all.isNotEmpty) {
      String md(DateTime d) => '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}';
      final end = all.reduce((a, b) => a.isAfter(b) ? a : b);
      label(md(t0), Offset(left, size.height - 14));
      label(md(end), Offset(size.width - right, size.height - 14), right: true);
      if (forecast.isNotEmpty && days.isNotEmpty) { // "hari ini" label too, unless it would touch an end label (~30 px wide)
        final today = DateTime.parse('${forecast.first['date']}').subtract(const Duration(days: 1));
        final tx = xd('${forecast.first['date']}') - step;
        if (tx - left > 40 && size.width - right - tx > 40) label(md(today), Offset(tx, size.height - 14), center: true, color: Tok.ink);
      }
    }
  }

  @override
  bool shouldRepaint(_Painter old) => old.days != days || old.forecast != forecast;
}

/// Legend swatch for the series: solid line + filled dot (actual) or dashed line + hollow dot (forecast).
class SeriesMark extends StatelessWidget {
  const SeriesMark({super.key, required this.forecast});
  final bool forecast;
  @override
  Widget build(BuildContext context) => ExcludeSemantics(child: SizedBox(width: 34, height: 16, child: CustomPaint(painter: _Series(forecast))));
}

class _Series extends CustomPainter {
  _Series(this.f);
  final bool f;
  @override
  void paint(Canvas canvas, Size size) {
    final c = size.center(Offset.zero);
    final col = f ? forecastColor : Tok.greenText;
    final p = Paint()..color = col..strokeWidth = 2.5..strokeCap = StrokeCap.round;
    if (f) {
      for (var x = 0.0; x < size.width; x += 9) {
        canvas.drawLine(Offset(x, c.dy), Offset((x + 5).clamp(0, size.width), c.dy), p);
      }
      canvas.drawCircle(c, 4.5, Paint()..color = Tok.white);
      canvas.drawCircle(c, 4.5, Paint()..color = col..style = PaintingStyle.stroke..strokeWidth = 2);
    } else {
      canvas.drawLine(Offset(0, c.dy), Offset(size.width, c.dy), p);
      canvas.drawCircle(c, 4, Paint()..color = col);
    }
  }

  @override
  bool shouldRepaint(_Series old) => old.f != f;
}

/// Legend swatch drawn with the same shapes as the chart.
class DayMark extends StatelessWidget {
  const DayMark(this.status, {super.key});
  final String status;
  @override
  Widget build(BuildContext context) => ExcludeSemantics(child: SizedBox(width: 16, height: 16, child: CustomPaint(painter: _Mark(status))));
}

class _Mark extends CustomPainter {
  _Mark(this.s);
  final String s;
  @override
  void paint(Canvas canvas, Size size) {
    final c = size.center(Offset.zero);
    switch (s) {
      case 'terjual':
        canvas.drawCircle(c, 4, Paint()..color = Tok.greenText);
      case 'nol terkonfirmasi':
        canvas.drawCircle(c, 4.5, Paint()..color = Tok.white);
        canvas.drawCircle(c, 4.5, Paint()..color = Tok.greenText..style = PaintingStyle.stroke..strokeWidth = 2);
      case 'stok habis':
        canvas.drawRect(Offset.zero & size, Paint()..color = Tok.mintLine);
        canvas.drawRect(Rect.fromCenter(center: c, width: 8, height: 8), Paint()..color = Tok.focus);
      default:
        final p = Paint()..color = Tok.inputLine..strokeWidth = 1;
        canvas.save();
        canvas.clipRect(Offset.zero & size);
        for (var k = -16.0; k < 16; k += 4) {
          canvas.drawLine(Offset(k, 16), Offset(k + 16, 0), p);
        }
        canvas.restore();
        canvas.drawRect(Offset.zero & size, Paint()..color = Tok.inputLine..style = PaintingStyle.stroke);
    }
  }

  @override
  bool shouldRepaint(_Mark old) => old.s != s;
}
