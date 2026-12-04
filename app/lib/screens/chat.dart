import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/quota.dart';
import '../core/review.dart';
import '../core/theme.dart';
import '../ui/evidence.dart';
import '../ui/labels.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'analysis.dart';

/// Remembers which persona / tab was open, so switching bottom tabs does not reset the chat.
class _ChatSel {
  String? personaId, applied;
  int tab = 0;
}

/// 02.4 as its own route (from "Wawancarai persona ini").
class ChatScreen extends StatelessWidget {
  const ChatScreen({super.key, this.productId, this.personaId, this.consult = false});
  final String? productId, personaId;
  final bool consult;
  @override
  Widget build(BuildContext context) => ScreenFrame(
        title: 'Chat',
        maxWidth: 1040,
        child: ChatBody(productId: productId, personaId: personaId, consult: consult),
      );
}

class ChatBody extends StatefulWidget {
  const ChatBody({super.key, this.productId, this.personaId, this.consult = false});
  final String? productId, personaId;
  final bool consult;
  @override
  State<ChatBody> createState() => _ChatBodyState();
}

class _ChatBodyState extends State<ChatBody> {
  bool _consultApplied = false;
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => AppScope.read(context).refreshQuota());
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final sel = app.cached('${app.business?.id}/chatsel', _ChatSel.new);
    if (widget.personaId != null && sel.applied != widget.personaId) {
      sel.applied = sel.personaId = widget.personaId;
      sel.tab = 0;
    }
    if (widget.consult && !_consultApplied) {
      _consultApplied = true;
      sel.tab = 1;
    }
    return AnalysisHost(
      productId: widget.productId,
      empty: const NoProduct(what: 'Chat persona butuh produk.'),
      builder: (c, p, ctl) => Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s12, Tok.s20, Tok.s8),
          child: Align(
            alignment: Alignment.centerLeft,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 680),
              child: Segments(
                labels: const ['Chatbot Persona', 'Konsultasi Bisnis'],
                index: sel.tab,
                onChanged: (i) => setState(() => sel.tab = i),
              ),
            ),
          ),
        ),
        Expanded(
          child: sel.tab == 1
              ? Align(alignment: Alignment.topLeft, child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 720), child: _Consult(product: p, ctl: ctl)))
              : _PersonaChat(product: p, ctl: ctl, sel: sel, onSel: () => setState(() {})),
        ),
      ]),
    );
  }
}

/// Chatbot Konsultasi Bisnis (F06). History and draft belong to the version, not to this tab, so switching
/// tabs or versions never mixes or loses them.
class _Consult extends StatefulWidget {
  const _Consult({required this.product, required this.ctl});
  final Product product;
  final AnalysisCtl ctl;
  @override
  State<_Consult> createState() => _ConsultState();
}

class _ConsultState extends State<_Consult> {
  final _scroll = ScrollController();
  ConsultCtl? _k;
  int _last = 0;

  @override
  void dispose() {
    _k?.removeListener(_onChange);
    _scroll.dispose();
    super.dispose();
  }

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

  static bool _insufficient(Json m) {
    final t = '${m['content']}';
    return m['insufficient'] == true || t.contains('\n\nPertanyaan: ') || t.startsWith('Belum ada bukti tersimpan');
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final no = app.versionNoFor(widget.product);
    final k = app.consultFor(widget.product, no);
    if (!identical(k, _k)) {
      _k?.removeListener(_onChange);
      _k = k..addListener(_onChange);
      _last = k.messages.length;
      WidgetsBinding.instance.addPostFrameCallback((_) => k.load());
    }
    final q = app.quota;
    final blocked = widget.ctl.isPersonal;
    return ListenableBuilder(
      listenable: Listenable.merge([k, k.draft]),
      builder: (context, _) => Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(Tok.s20, 4, Tok.s20, 4),
          child: Row(children: [_ReplyKiki(key: ValueKey(k), loaded: k.loaded, messages: k.messages), const SizedBox(width: 8), Expanded(child: Text('Konsultan bisnis · versi $no', style: ts(14, FontWeight.w700)))]),
        ),
        Expanded(
          child: ListView(controller: _scroll, padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s12), children: [
            if (blocked) ...[
              const Notice('Analisis ini memakai mode pribadi: konsultasi lewat aplikasi tidak tersedia. Riwayat yang sudah ada tetap tampil.', error: false),
              const SizedBox(height: Tok.s8),
            ],
            _QuotaLine(q),
            const SizedBox(height: Tok.s8),
            if (!k.loaded && !k.loadFailed) const Center(child: Padding(padding: EdgeInsets.all(16), child: CircularProgressIndicator())),
            if (k.loadFailed) Notice(k.error ?? 'Riwayat belum dapat dimuat.', action: () => k.load(), actionLabel: 'Muat ulang'),
            if (k.loaded && k.messages.isEmpty)
              Padding(padding: const EdgeInsets.symmetric(vertical: 12), child: Text('Belum ada percakapan untuk versi $no. Tanyakan, misalnya, mengapa status kesiapannya seperti sekarang.', style: ts(14, FontWeight.w400, Tok.sub))),
            for (final m in k.messages) _ConsultBubble(m: m, insufficient: m['role'] != 'owner' && _insufficient(m)),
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
                  key: const Key('consult-input'),
                  controller: k.draft,
                  minLines: 1,
                  maxLines: 4,
                  maxLength: 2000,
                  textInputAction: TextInputAction.send,
                  onSubmitted: (_) => blocked ? null : k.send(),
                  style: ts(14, FontWeight.w400),
                  decoration: const InputDecoration(hintText: 'Tanya konsultan bisnis...', counterText: ''),
                ),
              ),
              const SizedBox(width: 8),
              IconButton.filled(
                key: const Key('consult-send'),
                tooltip: 'Kirim pertanyaan',
                style: ButtonStyle(
                  minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
                  backgroundColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.disabled) ? Tok.line : Tok.ink),
                  foregroundColor: const WidgetStatePropertyAll(Tok.white),
                ),
                onPressed: blocked || !k.canSend ? null : k.send,
                icon: k.sending ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2.5, color: Tok.brown900)) : const Icon(Icons.send),
              ),
            ]),
          ]),
        ),
      ]),
    );
  }
}

String _short(String t) => t.length <= 140 ? t : '${t.substring(0, 140)}...';

class _ConsultBubble extends StatelessWidget {
  const _ConsultBubble({required this.m, required this.insufficient});
  final Json m;
  final bool insufficient;
  @override
  Widget build(BuildContext context) {
    final mine = m['role'] == 'owner';
    final refs = [for (final r in (m['refs'] as List? ?? const [])) r as Map];
    final facts = [for (final f in (m['facts'] as List? ?? const [])) f as Map];
    final bubble = Container(
      constraints: const BoxConstraints(maxWidth: 520),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: mine ? Tok.ink : Tok.white,
        border: mine ? null : Border.all(color: insufficient ? Tok.ink : Tok.line, width: insufficient ? 2 : 1),
        borderRadius: BorderRadius.circular(Tok.rBubble),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (insufficient) const Padding(padding: EdgeInsets.only(bottom: 6), child: Pill('Bukti belum cukup', dark: true)),
        SelectableText('${m['content']}', style: ts(14, FontWeight.w400, mine ? Tok.white : Tok.ink)),
        if (!mine && facts.isNotEmpty) ...[
          const SizedBox(height: 8),
          Container(
            key: const Key('consult-facts'),
            padding: const EdgeInsets.all(8),
            decoration: BoxDecoration(border: Border.all(color: Tok.line), borderRadius: BorderRadius.circular(8)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Angka dari data sistem', style: ts(11, FontWeight.w700, Tok.sub)),
              for (final f in facts)
                Padding(
                  padding: const EdgeInsets.only(top: 2),
                  child: Text('${f['label']}: ${f['value']}${f['origin'] != null ? ' (${f['origin']})' : ''}', style: ts(12, FontWeight.w400)),
                ),
            ]),
          ),
        ],
        if (!mine) ...[
          const SizedBox(height: 6),
          Wrap(spacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
            OriginLabel((m['origin'] ?? m['label'] ?? 'Simulasi AI') as String?),
            for (var i = 0; i < refs.length; i++)
              RefLink(type: '${refs[i]['type']}', id: '${refs[i]['id']}', label: _chipLabel(refs, i)),
          ]),
          for (final r in refs)
            if (r['text'] != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text('"${_short('${r['text']}')}"', style: ts(11, FontWeight.w400, Tok.sub)),
              ),
        ],
      ]),
    );
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(mainAxisAlignment: mine ? MainAxisAlignment.end : MainAxisAlignment.start, children: [Flexible(child: bubble)]),
    );
  }
}

class _PersonaChat extends StatelessWidget {
  const _PersonaChat({required this.product, required this.ctl, required this.sel, required this.onSel});
  final Product product;
  final AnalysisCtl ctl;
  final _ChatSel sel;
  final VoidCallback onSel;

  @override
  Widget build(BuildContext context) {
    if (!ctl.loaded && ctl.loadError == null) return const Center(child: CircularProgressIndicator());
    final ready = [for (final p in ctl.personas) if (p['state'] == 'selesai') p];
    if (ctl.run == null || ready.isEmpty) {
      return ListView(padding: const EdgeInsets.all(Tok.s20), children: [
        if (ctl.loadError != null) ...[Notice(ctl.loadError!, action: ctl.load, actionLabel: 'Muat ulang'), const SizedBox(height: 12)],
        Notice(ctl.running
            ? 'Analisis masih berjalan; persona bisa diajak bicara setelah tanggapan awalnya ada.'
            : 'Belum ada tanggapan awal persona untuk versi ini. Jalankan analisis dulu, lalu wawancarai persona.',
            error: false),
        const SizedBox(height: 12),
        if (!ctl.running)
          SecondaryButton('Ke perbandingan pesaing', onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => CompetitorScreen(productId: product.id)))),
      ]);
    }
    final app = AppScope.of(context);
    final cur = ready.firstWhere((p) => p['persona_id'] == sel.personaId, orElse: () => ready.first);
    final id = cur['persona_id'] as String;
    final no = app.versionNoFor(product);
    final chat = app.chatFor(product, no, id);
    return _Pane(key: ValueKey('${product.id}/$no/$id'), product: product, versionNo: no, ctl: ctl, persona: cur, chat: chat, personas: ready,
        onPick: (pid) {
          sel.personaId = pid;
          onSel();
        });
  }
}

class _Pane extends StatefulWidget {
  const _Pane({super.key, required this.product, required this.versionNo, required this.ctl, required this.persona, required this.chat, required this.personas, required this.onPick});
  final Product product;
  final int versionNo;
  final AnalysisCtl ctl;
  final Json persona;
  final ChatCtl chat;
  final List<Json> personas;
  final ValueChanged<String> onPick;
  @override
  State<_Pane> createState() => _PaneState();
}

class _PaneState extends State<_Pane> {
  final _statement = TextEditingController();
  final _scroll = ScrollController();
  late final HypothesisCtl _hyp = AppScope.read(context).hypothesesFor(widget.product, widget.versionNo);
  int _lastCount = 0;

  @override
  void initState() {
    super.initState();
    widget.chat.load().then((_) => _jumpEnd());
    _hyp.load();
    _lastCount = widget.chat.messages.length;
    widget.chat.addListener(_scrollOnNew);
  }

  @override
  void dispose() {
    widget.chat.removeListener(_scrollOnNew);
    _statement.dispose();
    _scroll.dispose();
    super.dispose();
  }

  void _jumpEnd() => WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _scroll.hasClients) _scroll.jumpTo(_scroll.position.maxScrollExtent);
      });

  void _scrollOnNew() {
    final n = widget.chat.messages.length;
    if (n == _lastCount) return;
    _lastCount = n;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final s = _scroll;
      if (!s.hasClients || !mounted) return;
      final end = s.position.maxScrollExtent;
      MediaQuery.disableAnimationsOf(context) ? s.jumpTo(end) : s.animateTo(end, duration: const Duration(milliseconds: 200), curve: Curves.easeOut);
    });
  }

  String _personaLabel(String? id) {
    for (final p in widget.personas) {
      if (p['persona_id'] == id) return '${(p['profile'] as Map?)?['label'] ?? 'Persona'}';
    }
    return 'Persona';
  }

  Future<void> _saveHypothesis() async {
    final chat = widget.chat;
    final ok = await _hyp.save(_statement.text.trim(), chat.selected.toList());
    if (!mounted || !ok) return;
    _statement.clear();
    chat.toggleSelecting();
    ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Hipotesis tersimpan.')));
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final chat = widget.chat;
    final q = app.quota;
    final p = widget.persona;
    final prof = (p['profile'] as Map?) ?? const {};
    return ListenableBuilder(
      listenable: Listenable.merge([chat, chat.draft, _hyp, _statement]),
      builder: (context, _) {
        final blocked = widget.ctl.isPersonal;
        final chatCol = Column(children: [
          // pinned, one row that scrolls sideways: the chosen persona is always visible
          SizedBox(
            height: 52,
            child: ListView(scrollDirection: Axis.horizontal, padding: const EdgeInsets.symmetric(horizontal: Tok.s20, vertical: 2), children: [
              for (final x in widget.personas)
                Padding(
                  padding: const EdgeInsets.only(right: 8),
                  child: ChoiceChip(
                    label: Text('${(x['profile'] as Map?)?['label'] ?? 'Persona'}'),
                    selected: x['persona_id'] == p['persona_id'],
                    onSelected: (_) => widget.onPick(x['persona_id'] as String),
                  ),
                ),
            ]),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(Tok.s20, 4, Tok.s20, 4),
            child: Row(children: [
              _ReplyKiki(key: ValueKey(chat), loaded: chat.loaded, messages: chat.messages),
              const SizedBox(width: 8),
              Expanded(child: Text('${prof['label'] ?? 'Persona'} · status awal: ${p['attitude']}', style: ts(14, FontWeight.w700))),
              const SizedBox(width: 8),
              OriginLabel(p['origin'] as String?),
            ]),
          ),
          Expanded(
            child: ListView(controller: _scroll, padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s12), children: [
              Text('Persona menjawab sebagai calon pembeli, dari sudut pandang orang pertama, berdasarkan tanggapan awalnya.', style: ts(12, FontWeight.w400, Tok.sub)),
              const SizedBox(height: Tok.s8),
              if (blocked) ...[
                Notice('Analisis ini memakai mode pribadi: tanggapan persona berasal dari sesi Claude Code pemilik di laptop dan diimpor lewat CLI. '
                    'Aplikasi tidak mengirim wawancara baru ke model; riwayat yang sudah diimpor tetap tampil.', error: false),
                const SizedBox(height: Tok.s8),
              ],
              _QuotaLine(q),
              const SizedBox(height: Tok.s8),
              if (!chat.loaded && !chat.loadFailed) const Center(child: Padding(padding: EdgeInsets.all(16), child: CircularProgressIndicator())),
              if (chat.loadFailed) Notice(chat.error ?? 'Riwayat belum dapat dimuat.', action: () => chat.load(), actionLabel: 'Muat ulang'),
              if (chat.loaded && chat.messages.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 12),
                  child: KikiNote(state: MascotState.idle, pose: 'senang', size: 72, text: 'Belum ada percakapan. Tanyakan apa pun ke ${prof['label'] ?? 'persona'}.'),
                ),
              if (chat.messages.isNotEmpty)
                Align(
                  alignment: Alignment.centerRight,
                  child: LinkButton(chat.selecting ? 'Batal pilih pesan' : 'Pilih pesan untuk hipotesis', onPressed: chat.toggleSelecting, align: Alignment.centerRight),
                ),
              for (final m in chat.messages) _Bubble(m: m, chat: chat, persona: p),
              if (chat.selecting) _HypothesisCard(chat: chat, hyp: _hyp, statement: _statement, onSave: _saveHypothesis),
              const SizedBox(height: Tok.s16),
              Semantics(header: true, child: Text('Hipotesis tersimpan (${_hyp.items.length})', style: ts(15, FontWeight.w700))),
              const SizedBox(height: 6),
              if (_hyp.error != null) Notice(_hyp.error!, action: _hyp.load, actionLabel: 'Muat ulang'),
              if (_hyp.loaded && _hyp.items.isEmpty) Text('Belum ada hipotesis untuk versi ini.', style: ts(13, FontWeight.w400, Tok.sub)),
              for (final h in _hyp.items) _HypothesisTile(h: h, label: _personaLabel(h['persona_id'] as String?)),
            ]),
          ),
          const Divider(height: 1),
          Container(
            color: Tok.chatBg,
            padding: const EdgeInsets.fromLTRB(Tok.s12, 8, Tok.s12, 8),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              if (chat.error != null && chat.loaded) Padding(padding: const EdgeInsets.only(bottom: 8), child: Notice(chat.error!)),
              Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
                Expanded(
                  child: TextField(
                    key: const Key('chat-input'),
                    controller: chat.draft,
                    minLines: 1,
                    maxLines: 4,
                    maxLength: 2000,
                    textInputAction: TextInputAction.send,
                    onSubmitted: (_) => blocked ? null : chat.send(),
                    style: ts(14, FontWeight.w400),
                    decoration: const InputDecoration(hintText: 'Tulis pertanyaan...', counterText: ''),
                  ),
                ),
                const SizedBox(width: 8),
                IconButton.filled(
                  key: const Key('chat-send'),
                  tooltip: 'Kirim pertanyaan',
                  style: ButtonStyle(
                    minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
                    backgroundColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.disabled) ? Tok.surface2 : Tok.btnBottom),
                    foregroundColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.disabled) ? Tok.sub : Tok.brown900),
                  ),
                  onPressed: blocked || !chat.canSend ? null : chat.send,
                  icon: chat.sending ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2.5, color: Tok.brown900)) : const Icon(Icons.send),
                ),
              ]),
            ]),
          ),
        ]);
        // wide screens: a reading-width chat column plus a context panel (who is answering, evidence of her first reaction)
        return LayoutBuilder(builder: (context, box) {
          if (box.maxWidth < Tok.phoneBreakpoint) return chatCol;
          return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(child: Align(alignment: Alignment.topLeft, child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 680), child: chatCol))),
            SizedBox(width: 300, child: Padding(padding: const EdgeInsets.fromLTRB(0, Tok.s12, Tok.s20, 0), child: _PersonaContext(p: p, quota: q))),
          ]);
        });
      },
    );
  }
}

/// Desktop side panel of 02.4: the persona as a card, so the reader knows who answers without scrolling the chat.
class _PersonaContext extends StatelessWidget {
  const _PersonaContext({required this.p, required this.quota});
  final Json p;
  final Quota? quota;
  @override
  Widget build(BuildContext context) {
    final prof = (p['profile'] as Map?) ?? const {};
    final sub = [if (prof['occupation'] != null) '${prof['occupation']}', if (prof['age'] != null) '${prof['age']} th'].join(' \u00B7 ');
    return SoftCard(
      key: const Key('persona-context'),
      child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          CircleAvatar(radius: 20, backgroundColor: Tok.mint, child: Text('${prof['label'] ?? 'P'}'.substring(0, 1).toUpperCase(), style: ts(15, FontWeight.w700))),
          const SizedBox(width: 10),
          Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('${prof['label'] ?? 'Persona'}', style: ts(15, FontWeight.w700)),
            if (sub.isNotEmpty) Text(sub, style: ts(12, FontWeight.w400, Tok.sub)),
          ])),
        ]),
        const SizedBox(height: 10),
        if (prof['budget'] != null) Text('Anggaran: ${prof['budget']}', style: ts(13, FontWeight.w400, Tok.sub)),
        if (prof['needs'] != null) Text('Kebutuhan: ${prof['needs']}', style: ts(13, FontWeight.w400, Tok.sub)),
        const SizedBox(height: 10),
        Text('Tanggapan awal: ${p['attitude']}', style: ts(13, FontWeight.w600)),
        if (p['reason'] != null) Padding(padding: const EdgeInsets.only(top: 4), child: Text('${p['reason']}', style: ts(13, FontWeight.w400))),
        const SizedBox(height: 8),
        OriginLabel(p['origin'] as String?),
      ]),
    );
  }
}

class _QuotaLine extends StatelessWidget {
  const _QuotaLine(this.q);
  final Quota? q;
  @override
  Widget build(BuildContext context) {
    final quota = q;
    if (quota == null) return const SizedBox.shrink();
    final text = quota.limit == null
        ? 'Pertanyaan tidak dibatasi.'
        : quota.exhausted
            ? 'Batas pertanyaan hari ini habis (${quota.limit}). Reset ${quota.resetText} waktu setempat. Pesan yang kamu tulis tetap tersimpan sebagai draf.'
            : 'Sisa ${quota.remaining} dari ${quota.limit} pertanyaan hari ini · reset ${quota.resetText} waktu setempat';
    return Semantics(
      liveRegion: true,
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Icon(quota.exhausted ? Icons.block : Icons.schedule, size: 16, color: quota.exhausted ? Tok.error : Tok.sub),
        const SizedBox(width: 6),
        Expanded(child: Text(text, key: const Key('quota-line'), style: ts(12, quota.exhausted ? FontWeight.w600 : FontWeight.w400, quota.exhausted ? Tok.error : Tok.sub))),
      ]),
    );
  }
}

class _Bubble extends StatelessWidget {
  const _Bubble({required this.m, required this.chat, required this.persona});
  final Json m;
  final ChatCtl chat;
  final Json persona;
  @override
  Widget build(BuildContext context) {
    final mine = m['role'] == 'owner';
    final id = '${m['message_id']}';
    final ev = [for (final e in (m['evidence_ids'] as List? ?? const [])) '$e'];
    final bubble = Container(
      constraints: const BoxConstraints(maxWidth: 420),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: mine ? Tok.brown900 : Tok.white,
        border: mine ? null : Border.all(color: Tok.divider),
        borderRadius: BorderRadius.circular(Tok.rBubble),
        boxShadow: mine ? null : [BoxShadow(color: Tok.brown900.withValues(alpha: .05), blurRadius: 12, offset: const Offset(0, 4))],
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        SelectableText('${m['content']}', style: ts(14, FontWeight.w400, mine ? Tok.white : Tok.ink)),
        if (!mine) ...[
          const SizedBox(height: 6),
          Wrap(spacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
            OriginLabel(m['origin'] as String?),
            for (var i = 0; i < ev.length; i++) EvidenceLink(evidenceId: ev[i], label: 'Bukti ${i + 1}'),
          ]),
        ],
      ]),
    );
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        mainAxisAlignment: mine ? MainAxisAlignment.end : MainAxisAlignment.start,
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          if (chat.selecting)
            Semantics(
              label: 'Pilih pesan ${mine ? 'kamu' : 'persona'}',
              child: Checkbox(value: chat.selected.contains(id), onChanged: (_) => chat.toggle(id)),
            ),
          Flexible(child: bubble),
        ],
      ),
    );
  }
}

class _HypothesisCard extends StatelessWidget {
  const _HypothesisCard({required this.chat, required this.hyp, required this.statement, required this.onSave});
  final ChatCtl chat;
  final HypothesisCtl hyp;
  final TextEditingController statement;
  final VoidCallback onSave;
  @override
  Widget build(BuildContext context) {
    final n = chat.selected.length;
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(color: Tok.white, border: Border.all(color: Tok.mintStroke, width: 1.5), borderRadius: BorderRadius.circular(Tok.rCard)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Dugaan dari percakapan', style: ts(14, FontWeight.w700)),
        Text(n == 0 ? 'Pilih satu pesan atau lebih sebagai dasar.' : '$n pesan dipilih sebagai dasar.', style: ts(12, FontWeight.w400, Tok.sub)),
        const SizedBox(height: 8),
        LabeledField(label: 'Hipotesis untuk diuji', controller: statement, maxLines: 3, hint: 'Contoh: pembeli ragu karena harganya di atas pembanding'),
        const SizedBox(height: 8),
        PrimaryButton('Simpan sebagai hipotesis', busy: hyp.saving, onPressed: n == 0 || statement.text.trim().isEmpty ? null : onSave),
      ]),
    );
  }
}

class _HypothesisTile extends StatelessWidget {
  const _HypothesisTile({required this.h, required this.label});
  final Json h;
  final String label;
  @override
  Widget build(BuildContext context) {
    final msgs = (h['supporting_messages'] as List? ?? const []);
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(color: Tok.lavender, borderRadius: BorderRadius.circular(Tok.rCard)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('${h['statement']}', style: ts(14, FontWeight.w600)),
        const SizedBox(height: 4),
        Text('Dasar: ${msgs.length} pesan${h['persona_id'] != null ? ' dari $label' : ''}', style: ts(12, FontWeight.w400, Tok.sub)),
        const SizedBox(height: 4),
        Wrap(spacing: 6, children: [for (final o in {for (final m in msgs) if ((m as Map)['origin'] != null) m['origin']}) OriginLabel(o as String?)]),
      ]),
    );
  }
}

/// Number only among refs of the same kind: "Tanggapan persona 1", "Tanggapan persona 2", but a lone "Penawaran pesaing".
String _chipLabel(List refs, int i) {
  String name(Object? r) => '${(r as Map)['label'] ?? r['type']}';
  final base = name(refs[i]);
  final same = [for (final r in refs) if (name(r) == base) r];
  return same.length < 2 ? base : '$base ${same.indexOf(refs[i]) + 1}';
}

/// SIDEKICK's own companion (never the persona's face): one short gesture when a NEW reply arrives. Opening a history, where the
/// whole list appears at once on load, and the owner's own message do not animate.
class _ReplyKiki extends StatefulWidget {
  const _ReplyKiki({super.key, required this.loaded, required this.messages});
  final bool loaded;
  final List<Json> messages;
  @override
  State<_ReplyKiki> createState() => _ReplyKikiState();
}

class _ReplyKikiState extends State<_ReplyKiki> {
  int _pulse = 0;
  late int _n = widget.messages.length; // the controller may reuse one mutable list, so remember the count ourselves
  late bool _was = widget.loaded;

  @override
  void didUpdateWidget(_ReplyKiki old) {
    super.didUpdateWidget(old);
    final m = widget.messages;
    if (_was && widget.loaded && m.length > _n && m.last['role'] != 'owner') _pulse++;
    _n = m.length;
    _was = widget.loaded;
  }

  @override
  Widget build(BuildContext context) => Mascot(size: 36, idlePose: 'senang', pulse: _pulse);
}
