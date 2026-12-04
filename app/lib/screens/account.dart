import 'package:material_ui/material_ui.dart';

import '../core/account.dart';
import '../core/analysis.dart' show Json;
import '../core/app_state.dart';
import '../core/theme.dart';
import '../ui/widgets.dart';

const _planIncludes = {
  'gratis': 'Satu produk (revisi versi dihitung sebagai produk yang sama), tiga persona, sepuluh pertanyaan chatbot per hari. Fitur Pro terkunci, data yang sudah ada tetap terbaca.',
  'pro': 'Produk tidak terbatas, analisis ulasan dan penjualan, perencanaan stok, What-If Business Simulator, Ringkasan Harian, dan tafsiran.',
  'kemitraan': 'Semua fitur Pro, ditambah akun pendamping untuk banyak UMKM dengan laporan perkembangan sesuai izin pemilik.',
};

/// F14: active plan, chat quota with reset time, and Kemitraan consent (owner) / mentees (mentor).
class AccountScreen extends StatefulWidget {
  const AccountScreen({super.key});
  @override
  State<AccountScreen> createState() => _AccountScreenState();
}

class _AccountScreenState extends State<AccountScreen> {
  AccountCtl? _ctl;
  final _email = TextEditingController();

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AppScope.read(context);
    final c = accountCtl(app);
    if (c != _ctl) {
      _ctl?.removeListener(_rebuild);
      _ctl = c..addListener(_rebuild);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        c.load();
        app.refreshQuota();
      });
    }
  }

  void _rebuild() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _ctl?.removeListener(_rebuild);
    _email.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final b = app.business;
    final c = _ctl!;
    if (b == null) return const ScreenFrame(title: 'Akun dan paket', child: SizedBox.shrink());
    return ScreenFrame(
      title: 'Akun dan paket',
      subtitle: app.email,
      child: ListView(padding: const EdgeInsets.all(Tok.s20), children: [
        Semantics(
          container: true,
          explicitChildNodes: true,
          child: SoftCard(key: const Key('plan-card'), padding: const EdgeInsets.all(Tok.s16), tint: true, child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
              Semantics(header: true, child: Text('Paket ${b.planLabel}', style: ts(17, FontWeight.w700))),
              Pill(b.isPro ? 'Fitur Pro terbuka' : 'Fitur Pro terkunci', dark: b.isPro),
              if (b.tester) const Pill('Hak penguji hackathon: 5 persona'),
            ]),
            const SizedBox(height: 6),
            Text(_planIncludes[b.plan] ?? '', style: ts(13, FontWeight.w400, Tok.sub)),
            const SizedBox(height: 8),
            Text(quotaText(app.quota), key: const Key('plan-quota'), style: ts(13, FontWeight.w500)),
            const SizedBox(height: 6),
            Text('Paket diatur oleh admin SIDEKICK. Belum ada pembayaran di aplikasi.', style: ts(12, FontWeight.w400, Tok.sub)),
          ]),
        )),
        if (c.error != null) ...[const SizedBox(height: Tok.s12), StateCard(kind: StateKind.failed, title: 'Paket belum dapat dimuat', body: c.error!, action: c.load, actionLabel: 'Muat ulang')],
        const SizedBox(height: Tok.s24),
        Semantics(header: true, child: Text('Izin pendamping', style: ts(15, FontWeight.w700))),
        const SizedBox(height: 4),
        Text('Pendamping Kemitraan hanya melihat ringkasan jumlah dan status usahamu, tidak pernah teks ulasan atau data pelanggan. Kamu bisa mencabut izin kapan saja.', style: ts(12, FontWeight.w400, Tok.sub)),
        const SizedBox(height: Tok.s12),
        if (!c.loaded && c.loading) const StateCard(kind: StateKind.loading, title: 'Memuat izin pendamping...'),
        if (c.loaded && c.invitations.isEmpty && c.partners.isEmpty) StateCard(kind: StateKind.empty, title: 'Belum ada izin pendamping', body: 'Belum ada undangan atau izin untuk usaha ${b.name}.'),
        for (final i in c.invitations) _Row(
          title: 'Undangan dari ${i['partner_name'] ?? 'pendamping'}',
          body: 'Menerima berarti pendamping boleh melihat ringkasan usaha ${b.name}.',
          actions: [
            OutlinedButton(style: buttonStyle(filled: false), onPressed: c.busy ? null : () => c.accept('${i['id']}'), child: const Text('Beri izin')),
            OutlinedButton(style: buttonStyle(filled: false), onPressed: c.busy ? null : () => c.decline('${i['id']}'), child: const Text('Tolak')),
          ],
        ),
        for (final p in c.partners) _Row(
          title: 'Izin aktif: ${p['partner_name'] ?? 'pendamping'}',
          body: 'Melihat ringkasan jumlah dan status usaha ${b.name}.',
          actions: [OutlinedButton(style: buttonStyle(filled: false), onPressed: c.busy ? null : () => c.revoke('${p['id']}'), child: Text('Cabut izin ${p['partner_name'] ?? ''}'.trim()))],
        ),
        if (b.isKemitraan) ..._mentor(c),
      ]),
    );
  }

  List<Widget> _mentor(AccountCtl c) => [
        const SizedBox(height: Tok.s24),
        Semantics(header: true, child: Text('Binaan Kemitraan', style: ts(15, FontWeight.w700))),
        const SizedBox(height: Tok.s8),
        LabeledField(label: 'Email pemilik usaha binaan', controller: _email, keyboard: TextInputType.emailAddress, action: TextInputAction.done, fieldKey: const ValueKey('f-invite-email'),
            helper: 'Pemilik harus memberi izin sebelum kamu melihat apa pun. Undangan tidak memberi tahu apakah email itu punya akun.'),
        const SizedBox(height: Tok.s8),
        PrimaryButton('Kirim undangan', busy: c.busy, onPressed: () async {
          final t = _email.text.trim();
          if (t.isEmpty) return;
          if (await c.invite(t)) _email.clear();
        }),
        if (c.mentorError != null) ...[const SizedBox(height: Tok.s8), Notice(c.mentorError!)],
        const SizedBox(height: Tok.s12),
        for (final s in c.sent.where((s) => s['status'] == 'diundang' || s['status'] == 'ditolak'))
          _Row(
            title: '${s['invited_email']}',
            body: s['status'] == 'diundang' ? 'Menunggu izin pemilik.' : 'Pemilik menolak undangan.',
            actions: [if (s['status'] == 'diundang') OutlinedButton(style: buttonStyle(filled: false), onPressed: c.busy ? null : () => c.cancelSent('${s['id']}'), child: Text('Tarik undangan ${s['invited_email']}'))],
          ),
        if (c.loaded && c.mentees.isEmpty) Text('Belum ada usaha binaan yang memberi izin.', style: ts(13, FontWeight.w400, Tok.sub)),
        for (final m in c.mentees) _Mentee(m: m, onRevoke: () => c.cancelSent('${m['link_id']}')),
      ];
}

class _Row extends StatelessWidget {
  const _Row({required this.title, required this.body, required this.actions, this.details = const []});
  final String title, body;
  final List<Widget> actions, details;
  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: SoftCard(
          padding: const EdgeInsets.all(12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, style: ts(14, FontWeight.w600)),
            const SizedBox(height: 2),
            Text(body, style: ts(13, FontWeight.w400, Tok.sub)),
            ...details,
            if (actions.isNotEmpty) ...[const SizedBox(height: 8), Wrap(spacing: 8, runSpacing: 8, children: actions)],
          ]),
        ),
      );
}

/// A mentee's progress report: counts and states only (the server never sends review text).
class _Mentee extends StatelessWidget {
  const _Mentee({required this.m, required this.onRevoke});
  final Json m;
  final VoidCallback onRevoke;
  @override
  Widget build(BuildContext context) {
    final ps = [for (final p in (m['products'] as List)) p as Json];
    String status(Object? s) => s == null ? 'belum dijalankan' : '$s';
    return _Row(
      title: '${m['business_name']}',
      body: ps.isEmpty ? 'Belum ada produk.' : 'Ringkasan ${ps.length} produk',
      details: [
        for (final p in ps)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
                '${p['name']} (versi ${p['version_no']}, ${p['stage']}): ${p['review_count']} ulasan (${p['reviews_unanalysed']} belum dianalisis), '
                '${p['sales_days']} hari penjualan${p['last_sale_on'] != null ? ', terakhir ${p['last_sale_on']}' : ''}, analisis persona ${status(p['persona_analysis_status'])}.',
                style: ts(13, FontWeight.w400)),
          ),
      ],
      actions: [OutlinedButton(style: buttonStyle(filled: false), onPressed: onRevoke, child: Text('Akhiri akses ${m['business_name']}'))],
    );
  }
}
