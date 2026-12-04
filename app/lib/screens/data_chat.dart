import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart' show Json;
import '../core/app_state.dart';
import '../core/datachat.dart';
import '../core/models.dart';
import '../core/ops.dart';
import '../core/theme.dart';
import '../ui/evidence.dart';
import '../ui/labels.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'connect.dart';

const _examples = ['Berapa total penjualan minggu lalu?', 'Berapa prediksi 7 hari ke depan?', 'Apa yang paling sering dikeluhkan pelanggan?'];

/// "5-11 Des" / "28 Nov-4 Des" for the period chip.
String shortRange(String a, String b) {
  final x = fmtDate(a).split(' '), y = fmtDate(b).split(' ');
  if (x.length < 3 || y.length < 3) return '$a–$b';
  return x[1] == y[1] ? '${x[0]}–${y[0]} ${y[1]}' : '${x[0]} ${x[1]}–${y[0]} ${y[1]}';
}

/// "Tanya Data Usaha" (F10): questions about the product's own sales, forecast and reviews. Numbers come from the backend;
/// each answer lists its sources, which open in the shared evidence panel (beside on wide screens, bottom sheet on phones).
class DataChatScreen extends StatelessWidget {
  const DataChatScreen({super.key, required this.product, this.period});
  final Product product;

  /// (from, to) as ISO dates of the period the owner was looking at, or null when none was shown.
  final (String, String)? period;

  @override
  Widget build(BuildContext context) => ScreenFrame(
        title: 'Tanya Data Usaha',
        subtitle: product.latest.name,
        maxWidth: 1040,
        child: EvidenceScope(child: _Body(product: product, initial: period)),
      );
}

class _Body extends StatefulWidget {
  const _Body({required this.product, required this.initial});
  final Product product;
  final (String, String)? initial;
  @override
  State<_Body> createState() => _BodyState();
}

class _BodyState extends State<_Body> {
  final _scroll = ScrollController();
  late (String, String)? _period = widget.initial; // sent only while the chip is still there
  DataChatCtl? _k;
  int _last = 0;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_k == null) {
      final k = dataChatFor(AppScope.read(context), widget.product.id);
      _k = k..addListener(_onChange);
      _last = k.messages.length;
      WidgetsBinding.instance.addPostFrameCallback((_) => k.load().then((_) => _jumpEnd()));
    }
  }

  @override
  void dispose() {
    _k?.removeListener(_onChange);
    _scroll.dispose();
    super.dispose();
  }

  void _jumpEnd() => WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _scroll.hasClients) _scroll.jumpTo(_scroll.position.maxScrollExtent);
      });

  void _onChange() {
    final n = _k?.messages.length ?? 0;
    if (n == _last) return;
    _last = n;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scroll.hasClients) return;
      final end = _scroll.position.maxScrollExtent;
      MediaQuery.disableAnimationsOf(context) ? _scroll.jumpTo(end) : _scroll.animateTo(end, duration: const Duration(milliseconds: 200), curve: Curves.easeOut);
    });
  }

  void _ask(String text) {
    _k!.draft.text = text;
    _k!.send(period: _period);
  }

  @override
  Widget build(BuildContext context) {
    final k = _k!;
    return ListenableBuilder(
      listenable: Listenable.merge([k, k.draft]),
      builder: (context, _) => Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(Tok.s20, 4, Tok.s20, 4),
          child: Row(children: [
            Mascot(size: 36, idlePose: 'senang', state: k.sending ? MascotState.thinking : MascotState.idle, pulse: k.replies),
            const SizedBox(width: 8),
            if (_period != null)
              InputChip(
                key: const Key('dc-period'),
                label: Text('Periode: ${shortRange(_period!.$1, _period!.$2)}'),
                deleteButtonTooltipMessage: 'Hapus periode',
                onDeleted: () => setState(() => _period = null),
              ),
          ]),
        ),
        Expanded(
          child: ListView(controller: _scroll, padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s12), children: [
            if (!k.loaded && !k.loadFailed) const Center(child: Padding(padding: EdgeInsets.all(16), child: CircularProgressIndicator())),
            if (k.loadFailed) Notice(k.error ?? 'Riwayat belum dapat dimuat.', action: () => k.load(), actionLabel: 'Muat ulang'),
            if (k.loaded && k.messages.isEmpty) ...[
              Text('Coba tanyakan', style: ts(14, FontWeight.w600, Tok.sub)),
              const SizedBox(height: 8),
              for (final e in _examples)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Align(
                    alignment: Alignment.centerLeft,
                    child: OutlinedButton(
                      key: ValueKey('dc-example-$e'),
                      style: buttonStyle(filled: false).copyWith(minimumSize: const WidgetStatePropertyAll(Size(48, 48)), alignment: Alignment.centerLeft),
                      onPressed: k.sending ? null : () => _ask(e),
                      child: Text(e, textAlign: TextAlign.left),
                    ),
                  ),
                ),
            ],
            for (final m in k.messages)
              m['role'] == 'user'
                  ? _UserBubble('${m['content']}')
                  : _Answer(m: m, productId: widget.product.id, ctl: k),
          ]),
        ),
        const Divider(height: 1),
        Container(
          color: Tok.chatBg,
          padding: const EdgeInsets.fromLTRB(Tok.s12, 8, Tok.s12, 8),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            if (k.error != null && k.loaded) Padding(padding: const EdgeInsets.only(bottom: 8), child: Notice(k.error!)),
            Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
              Expanded(
                child: TextField(
                  key: const Key('dc-input'),
                  controller: k.draft,
                  minLines: 1,
                  maxLines: 4,
                  maxLength: 2000,
                  textInputAction: TextInputAction.send,
                  onSubmitted: (_) => k.canSend ? k.send(period: _period) : null,
                  style: ts(14, FontWeight.w400),
                  decoration: const InputDecoration(hintText: 'Tanya data usahamu...', counterText: ''),
                ),
              ),
              const SizedBox(width: 8),
              IconButton.filled(
                key: const Key('dc-send'),
                tooltip: 'Kirim pertanyaan',
                style: ButtonStyle(
                  minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
                  backgroundColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.disabled) ? Tok.line : Tok.ink),
                  foregroundColor: const WidgetStatePropertyAll(Tok.white),
                ),
                onPressed: k.canSend ? () => k.send(period: _period) : null,
                icon: k.sending ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2.5, color: Tok.brown900)) : const Icon(Icons.send),
              ),
            ]),
          ]),
        ),
      ]),
    );
  }
}

class _UserBubble extends StatelessWidget {
  const _UserBubble(this.text);
  final String text;
  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 4),
        child: Row(mainAxisAlignment: MainAxisAlignment.end, children: [
          Flexible(
            child: Container(
              constraints: const BoxConstraints(maxWidth: 520),
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(color: Tok.ink, borderRadius: BorderRadius.circular(Tok.rBubble)),
              child: SelectableText(text, style: ts(14, FontWeight.w400, Tok.white)),
            ),
          ),
        ]),
      );
}

class _Answer extends StatelessWidget {
  const _Answer({required this.m, required this.productId, required this.ctl});
  final Json m;
  final String productId;
  final DataChatCtl ctl;

  @override
  Widget build(BuildContext context) {
    final id = '${m['message_id']}';
    final refs = [for (final r in (m['refs'] as List? ?? const [])) r as Json];
    final quotes = [for (final q in (m['quotes'] as List? ?? const [])) q as Json];
    final expl = m['explanation'] as String?;
    final failed = m['ai_status'] == 'gagal';
    final busy = ctl.explaining.contains(id);
    final err = ctl.explainError[id];
    final reset = m['reset_at'] as String?;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(children: [
        Flexible(
          child: Container(
            key: Key('dc-answer-$id'),
            constraints: const BoxConstraints(maxWidth: 560),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: Tok.white, border: Border.all(color: Tok.line), borderRadius: BorderRadius.circular(Tok.rBubble)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              SelectableText('${m['content']}', style: ts(16, FontWeight.w700)),
              if (expl != null && expl.isNotEmpty) ...[const SizedBox(height: 8), SelectableText(expl, key: Key('dc-explanation-$id'), style: ts(14, FontWeight.w400))],
              for (final q in quotes)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(8),
                    decoration: BoxDecoration(color: Tok.chatBg, borderRadius: BorderRadius.circular(8)),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      SelectableText('"${q['text']}"', style: ts(13, FontWeight.w400)),
                      if (q['date'] != null) Text(fmtDate(q['date']), style: ts(11, FontWeight.w400, Tok.sub)),
                    ]),
                  ),
                ),
              if (failed) ...[
                const SizedBox(height: 8),
                Text('${m['ai_message'] ?? 'Penjelasan AI belum tersedia'}', key: Key('dc-ai-down-$id'), style: ts(13, FontWeight.w500, Tok.sub)),
                if (reset != null) Text('Batas harian tercapai. Coba lagi setelah ${DataChatCtl.resetText(reset)}.', style: ts(12, FontWeight.w400, Tok.sub)),
                if (err != null) Text(err, style: ts(12, FontWeight.w500, const Color(0xFF9E2222))),
                SecondaryButton(busy ? 'Menjelaskan...' : 'Coba lagi', key: Key('dc-retry-$id'), onPressed: busy ? null : () => ctl.explain(id)),
              ],
              if (m['empty'] == true || m['action'] == 'unggah_penjualan') ...[
                const SizedBox(height: 8),
                PrimaryButton('Unggah data penjualan',
                    onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => ConnectDataScreen(productId: productId)))),
              ],
              const SizedBox(height: 6),
              Wrap(spacing: 8, runSpacing: 0, crossAxisAlignment: WrapCrossAlignment.center, children: [
                if (_badge(m, refs) != null) OriginLabel(_badge(m, refs)),
                for (final r in refs) EvidenceLink(key: ValueKey('dc-src-$id-${r['n']}'), evidenceId: 'dc:$productId:$id:${r['n']}', label: '${r['label']}'),
              ]),
            ]),
          ),
        ),
      ]),
    );
  }
}

/// Answer badge: a forecast has not happened, so all-forecast refs never read "Data Aktual" (demo stays "Data Demo").
String? _badge(Map m, List refs) {
  final o = (m['origin'] ?? 'Data Aktual') as String?;
  if (m['empty'] == true && o != 'Data Demo') return null; // nothing observed, so no origin badge
  final allForecast = refs.isNotEmpty && refs.every((r) => r['kind'] == 'prediksi');
  return allForecast && o != 'Data Demo' ? 'Perkiraan' : o;
}
