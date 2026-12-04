import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart';
import '../core/models.dart';
import '../core/review.dart';
import '../core/theme.dart';
import '../ui/labels.dart';
import '../ui/widgets.dart';

/// "Catat Uji Nyata": criteria + real test panel opened on the active screen (a modal sheet, 560 wide max).
/// Focus goes back to the button that opened it.
Future<void> showRealTestPanel(BuildContext context, ReviewCtl ctl, Product product, {required FocusNode returnFocus}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    backgroundColor: Tok.white,
    constraints: BoxConstraints(maxWidth: 560, maxHeight: MediaQuery.sizeOf(context).height * .92),
    builder: (c) => RealTestPanel(ctl: ctl, onClose: () => Navigator.of(c).pop()),
  ).whenComplete(() {
    if (returnFocus.canRequestFocus && returnFocus.context != null) returnFocus.requestFocus();
  });
}

String today() {
  final n = DateTime.now();
  String two(int x) => x.toString().padLeft(2, '0');
  return '${n.year}-${two(n.month)}-${two(n.day)}';
}

class RealTestPanel extends StatefulWidget {
  const RealTestPanel({super.key, required this.ctl, required this.onClose});
  final ReviewCtl ctl;
  final VoidCallback onClose;
  @override
  State<RealTestPanel> createState() => _RealTestPanelState();
}

class _RealTestPanelState extends State<RealTestPanel> {
  final _minP = TextEditingController(), _share = TextEditingController(), _cNote = TextEditingController();
  final _date = TextEditingController(text: today()), _part = TextEditingController(), _int = TextEditingController(), _notes = TextEditingController();
  bool _confirmed = false;
  Map<String, String> _cErr = {}, _tErr = {};
  String? _tDone, _cDone;

  @override
  void dispose() {
    for (final c in [_minP, _share, _cNote, _date, _part, _int, _notes]) {
      c.dispose();
    }
    super.dispose();
  }

  ReviewCtl get c => widget.ctl;

  Future<void> _saveCriteria() async {
    final e = <String, String>{};
    final n = int.tryParse(_minP.text.trim());
    final s = double.tryParse(_share.text.trim().replaceAll(',', '.'));
    if (n == null || n < 1) e['minParticipants'] = 'Isi bilangan bulat, minimal 1';
    if (s == null || s < 0 || s > 100) e['sharePercent'] = 'Isi persentase antara 0 dan 100';
    if (e.isNotEmpty) return setState(() => _cErr = e);
    final r = await c.addCriteria(minParticipants: n!, sharePercent: s!, note: _cNote.text);
    if (!mounted) return;
    setState(() {
      _cErr = r;
      _cDone = r.isEmpty ? 'Kriteria tercatat untuk versi ${c.versionNo}.' : null;
    });
  }

  Future<void> _saveTest() async {
    final e = <String, String>{};
    final p = int.tryParse(_part.text.trim());
    final i = int.tryParse(_int.text.trim());
    if (!RegExp(r'^\d{4}-\d{2}-\d{2}$').hasMatch(_date.text.trim()) || DateTime.tryParse(_date.text.trim()) == null) {
      e['date'] = 'Tulis tanggal seperti 2026-12-01';
    }
    if (p == null || p < 1) e['participants'] = 'Isi jumlah peserta, minimal 1';
    if (i == null || i < 0) {
      e['interested'] = 'Isi jumlah yang tertarik (boleh 0)';
    } else if (p != null && i > p) {
      e['interested'] = 'Yang tertarik tidak boleh melebihi jumlah peserta';
    }
    if (!_confirmed) e['confirm'] = 'Konfirmasi dulu bahwa uji ini benar-benar terjadi.';
    if (e.isNotEmpty) return setState(() => _tErr = e);
    final r = await c.addTest(date: _date.text.trim(), participants: p!, interested: i!, notes: _notes.text);
    if (!mounted) return;
    setState(() {
      _tErr = r;
      if (r.isEmpty) {
        _tDone = 'Uji tercatat. Lihat di bawah apakah uji ini dihitung.';
        _part.clear();
        _int.clear();
        _notes.clear();
        _confirmed = false;
      } else {
        _tDone = null;
      }
    });
  }

  /// Why a recorded test does or does not count (server reasons first, then the rule that applies).
  String _explain(Json t) {
    final id = '${t['test_id']}';
    for (final r in c.reasons) {
      if (r.contains(id)) return r.replaceAll(id, 'ini');
    }
    if (t['origin'] != 'Data Aktual') return 'Tidak dihitung: berasal dari ${t['origin']}. Hanya Data Aktual yang bisa menaikkan status.';
    if (c.criteria.isEmpty) return 'Belum dihitung: kriteria pemilik untuk versi ini belum dicatat.';
    final cur = c.criteria.first;
    final n = (t['participants'] as num).toInt(), k = (t['interested'] as num).toInt();
    final need = (double.tryParse('${cur['min_interested_share']}') ?? 0) * 100;
    final pct = n == 0 ? 0 : k * 100 / n;
    if (n < (cur['min_participants'] as num) || pct < need) {
      final why = [
        if (n < (cur['min_participants'] as num)) '$n peserta, kriteria minimal ${cur['min_participants']}',
        if (pct < need) '${pct.round()}% tertarik, kriteria minimal ${need.round()}%',
      ].join('; ');
      return 'Belum memenuhi kriteria: $why. Status tidak naik karena uji ini.';
    }
    return 'Dihitung terhadap kriteria versi ${c.versionNo}. Syaratnya: memenuhi kriteria dan sudah ada tinjauan yang menyetujui sesudah uji ini. Uji pada versi lain tidak dihitung di sini.';
  }

  @override
  Widget build(BuildContext context) {
    return CallbackShortcuts(
      bindings: {const SingleActivator(LogicalKeyboardKey.escape): widget.onClose},
      child: FocusScope(
        child: ListenableBuilder(
          listenable: c,
          builder: (context, _) {
            final cur = c.criteria.isEmpty ? null : c.criteria.first;
            final err = _cErr['_'] ?? _tErr['_'];
            return ListView(padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s24), children: [
              Row(children: [
                Expanded(child: Semantics(header: true, child: Text('Kriteria dan uji nyata · versi ${c.versionNo}', style: ts(17, FontWeight.w700)))),
                IconButton(autofocus: true, tooltip: 'Tutup panel', icon: const Icon(Icons.close), onPressed: widget.onClose, style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48)))),
              ]),
              if (c.isDemo) ...[
                const Notice('Usaha demo: uji selalu dicatat sebagai Data Demo dan tidak membuktikan apa pun tentang pasar nyata.', error: false),
                const SizedBox(height: Tok.s12),
              ],
              Text('1. Kriteria lulus', style: ts(15, FontWeight.w700)),
              const SizedBox(height: 4),
              Text(
                  cur == null
                      ? 'Belum ada kriteria. Tetapkan ambang yang kamu anggap cukup sebelum menilai hasil uji.'
                      : 'Berlaku: minimal ${cur['min_participants']} peserta dan ${(double.parse('${cur['min_interested_share']}') * 100).toStringAsFixed(0)}% tertarik.'
                          '${cur['note'] != null ? ' ${cur['note']}' : ''}',
                  style: ts(13, FontWeight.w400, Tok.sub)),
              const SizedBox(height: Tok.s12),
              LabeledField(label: 'Minimal peserta', controller: _minP, fieldKey: const Key('crit-min'), keyboard: TextInputType.number, formatters: [FilteringTextInputFormatter.digitsOnly], error: _cErr['minParticipants']),
              const SizedBox(height: Tok.s12),
              LabeledField(label: 'Minimal yang tertarik (%)', controller: _share, fieldKey: const Key('crit-share'), keyboard: const TextInputType.numberWithOptions(decimal: true), error: _cErr['sharePercent']),
              const SizedBox(height: Tok.s12),
              LabeledField(label: 'Catatan (opsional)', controller: _cNote),
              const SizedBox(height: Tok.s12),
              SecondaryButton(c.saving ? 'Menyimpan...' : 'Simpan kriteria', onPressed: c.saving ? null : _saveCriteria),
              if (_cDone != null) Padding(padding: const EdgeInsets.only(top: 8), child: Notice(_cDone!, error: false)),
              const Divider(height: Tok.s32),
              Row(children: [
                Expanded(child: Text('2. Catat uji dengan calon pembeli', style: ts(15, FontWeight.w700))),
                OriginLabel(c.isDemo ? 'Data Demo' : 'Data Aktual'),
              ]),
              const SizedBox(height: Tok.s12),
              LabeledField(label: 'Tanggal uji (TTTT-BB-HH)', controller: _date, fieldKey: const Key('test-date'), error: _tErr['date']),
              const SizedBox(height: Tok.s12),
              LabeledField(label: 'Jumlah peserta', controller: _part, fieldKey: const Key('test-participants'), keyboard: TextInputType.number, formatters: [FilteringTextInputFormatter.digitsOnly], error: _tErr['participants']),
              const SizedBox(height: Tok.s12),
              LabeledField(label: 'Yang tertarik', controller: _int, fieldKey: const Key('test-interested'), keyboard: TextInputType.number, formatters: [FilteringTextInputFormatter.digitsOnly], error: _tErr['interested']),
              const SizedBox(height: Tok.s12),
              LabeledField(label: 'Catatan (opsional)', controller: _notes, maxLines: 3),
              const SizedBox(height: Tok.s12),
              CheckboxListTile(
                key: const Key('test-confirm'),
                contentPadding: EdgeInsets.zero,
                controlAffinity: ListTileControlAffinity.leading,
                value: _confirmed,
                onChanged: (v) => setState(() => _confirmed = v ?? false),
                title: Text(c.isDemo ? 'Saya mengerti ini uji contoh Data Demo.' : 'Saya mengonfirmasi uji ini benar-benar terjadi dengan calon pembeli nyata.', style: ts(13, FontWeight.w500)),
                subtitle: _tErr['confirm'] == null ? null : Text(_tErr['confirm']!, style: ts(12, FontWeight.w500, Tok.error)),
              ),
              const SizedBox(height: Tok.s8),
              PrimaryButton('Catat uji', busy: c.saving, onPressed: _saveTest),
              if (err != null) Padding(padding: const EdgeInsets.only(top: 8), child: Notice(err)),
              if (_tDone != null) Padding(padding: const EdgeInsets.only(top: 8), child: Notice(_tDone!, error: false)),
              const SizedBox(height: Tok.s16),
              Text('Uji tercatat (${c.tests.length})', style: ts(15, FontWeight.w700)),
              if (c.tests.isEmpty) Text('Belum ada uji pada versi ${c.versionNo}.', style: ts(13, FontWeight.w400, Tok.sub)),
              for (final t in c.tests)
                Container(
                  margin: const EdgeInsets.only(top: 8),
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(border: Border.all(color: Tok.line), borderRadius: BorderRadius.circular(Tok.rCard)),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Row(children: [
                      Expanded(child: Text('${t['interested']} dari ${t['participants']} tertarik · ${dateOf2(t['observed_on'])}', style: ts(13, FontWeight.w600))),
                      OriginLabel(t['origin'] as String?),
                    ]),
                    if (t['notes'] != null) Text('${t['notes']}', style: ts(12, FontWeight.w400, Tok.sub)),
                    const SizedBox(height: 4),
                    Text(_explain(t), key: Key('explain-${t['test_id']}'), style: ts(12, FontWeight.w400)),
                  ]),
                ),
            ]);
          },
        ),
      ),
    );
  }
}

String dateOf2(Object? x) => '${x ?? ''}'.split('T').first;
