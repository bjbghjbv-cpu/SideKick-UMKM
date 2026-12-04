import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../core/api.dart';
import '../core/app_state.dart';
import '../core/theme.dart';
import '../core/nav.dart';
import 'stage.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';

const _connectionMsg = 'Tidak dapat terhubung ke server. Isianmu tetap tersimpan di layar.';

Widget _authBody(List<Widget> children) => Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 440),
        child: ListView(padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s16, Tok.s20, Tok.s24), children: children),
      ),
    );

/// After a successful submit the browser keeps its autofill <form> (and the typed password) in the DOM.
/// Let the browser save first, then close the autofill context and blank the controllers.
void _wipeSecrets(List<TextEditingController> cs) {
  TextInput.finishAutofillContext();
  try {
    for (final c in cs) {
      c.clear();
    }
  } catch (_) {} // already disposed: nothing left to clear
}

/// 01.4 Masuk. Keeps the email after a failed attempt.
class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key, this.notice});
  final String? notice;
  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _email = TextEditingController(), _pw = TextEditingController();
  bool _busy = false;
  String? _banner, _emailErr, _pwErr;
  bool _bannerIsError = true;

  @override
  void initState() {
    super.initState();
    if (widget.notice != null) {
      _banner = widget.notice;
      _bannerIsError = false;
    }
  }

  @override
  void dispose() {
    _email.dispose();
    _pw.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_busy) return;
    final email = _email.text.trim();
    setState(() {
      _emailErr = email.isEmpty ? 'Wajib diisi' : null;
      _pwErr = _pw.text.isEmpty ? 'Wajib diisi' : null;
      _banner = null;
    });
    if (_emailErr != null || _pwErr != null) return;
    setState(() => _busy = true);
    final app = AppScope.read(context);
    try {
      await app.login(email, _pw.text); // Root swaps to the shell (existing account: 03.1)
      _wipeSecrets([_pw]);
    } on NetworkFailure {
      _fail(_connectionMsg);
    } on ApiException catch (e) {
      _fail(e.message, fields: e.fieldErrors);
    }
  }

  void _fail(String msg, {Map<String, String> fields = const {}}) {
    if (!mounted) return;
    setState(() {
      _busy = false;
      _bannerIsError = true;
      _banner = msg;
      _emailErr = fields['email'];
      _pwErr = fields['password'];
    });
  }

  Future<void> _google() async {
    try {
      await AppScope.read(context).api.post('/auth/google');
    } on NetworkFailure {
      _fail(_connectionMsg);
    } on ApiException catch (e) {
      _fail(e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Tok.white,
      body: Backdrop(
        top: Tok.bgMintTop,
        child: SafeArea(
          child: _authBody([
            const Center(child: Mascot(size: 150, idlePose: 'senang', greet: true)),
            const SizedBox(height: Tok.s4),
            Semantics(header: true, child: Text('SIDEKICK', textAlign: TextAlign.center, style: tsDisplay(30))),
            const SizedBox(height: 2),
            Text('Keputusan usaha, lebih yakin.', textAlign: TextAlign.center, style: ts(15, FontWeight.w400, Tok.sub)),
            const SizedBox(height: Tok.s24),
            Container(
              padding: const EdgeInsets.all(Tok.s20),
              decoration: BoxDecoration(
                  color: Tok.white.withValues(alpha: .6), borderRadius: BorderRadius.circular(Tok.rCard), border: Border.all(color: Tok.white, width: 1.2)),
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                _AuthSegment(
                    selected: 0,
                    labels: const ['Masuk', 'Daftar'],
                    onTap: (i) {
                      if (i == 1) Navigator.of(context).push(MaterialPageRoute(builder: (_) => const RegisterScreen()));
                    }),
                const SizedBox(height: Tok.s16),
                if (_banner != null) ...[Notice(_banner!, error: _bannerIsError), const SizedBox(height: Tok.s12)],
                LabeledField(
                    label: 'Email',
                    controller: _email,
                    hint: 'nama@email.com',
                    error: _emailErr,
                    keyboard: TextInputType.emailAddress,
                    autofill: const [AutofillHints.email],
                    fieldKey: const Key('login-email')),
                const SizedBox(height: Tok.s12),
                LabeledField(
                    label: 'Kata sandi',
                    controller: _pw,
                    obscure: true,
                    error: _pwErr,
                    action: TextInputAction.done,
                    autofill: const [AutofillHints.password],
                    onSubmitted: _submit,
                    fieldKey: const Key('login-password')),
                LinkButton('Lupa kata sandi?',
                    align: Alignment.centerLeft,
                    onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const RecoveryScreen()))),
                PrimaryButton('Masuk', onPressed: _submit, busy: _busy),
                const SizedBox(height: Tok.s12),
                Row(children: [
                  const Expanded(child: Divider(color: Tok.divider)),
                  Padding(padding: const EdgeInsets.symmetric(horizontal: 12), child: Text('atau', style: ts(13, FontWeight.w400, Tok.sub))),
                  const Expanded(child: Divider(color: Tok.divider)),
                ]),
                const SizedBox(height: Tok.s12),
                SecondaryButton('Masuk dengan Google', onPressed: _google),
              ]),
            ),
            const SizedBox(height: Tok.s8),
            LinkButton('Belum punya akun? Daftar',
                onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const RegisterScreen()))),
          ]),
        ),
      ),
    );
  }
}

/// Figma "Segmented Control" (36 px, radius 10, selected = white tab). Used for Masuk | Daftar.
class _AuthSegment extends StatelessWidget {
  const _AuthSegment({required this.selected, required this.labels, required this.onTap});
  final int selected;
  final List<String> labels;
  final ValueChanged<int> onTap;
  @override
  Widget build(BuildContext context) => Container(
        height: 44,
        padding: const EdgeInsets.all(2),
        decoration: BoxDecoration(color: Tok.surface2, borderRadius: BorderRadius.circular(10)),
        child: Row(children: [
          for (var i = 0; i < labels.length; i++)
            Expanded(
              child: Semantics(
                button: true,
                selected: i == selected,
                label: i == selected ? '${labels[i]}, dipilih' : labels[i],
                excludeSemantics: true,
                child: InkWell(
                  borderRadius: BorderRadius.circular(8),
                  onTap: () => onTap(i),
                  focusColor: Tok.focus.withValues(alpha: .15),
                  child: Container(
                    alignment: Alignment.center,
                    decoration: BoxDecoration(color: i == selected ? Tok.white : null, borderRadius: BorderRadius.circular(8)),
                    child: ExcludeSemantics(child: Text(labels[i], style: ts(13, FontWeight.w600, i == selected ? Tok.ink : Tok.sub))),
                  ),
                ),
              ),
            ),
        ]),
      );
}

/// 01.5 Daftar. No industry here: the PRD moves it to the product profile (02.1).
class RegisterScreen extends StatefulWidget {
  const RegisterScreen({super.key});
  @override
  State<RegisterScreen> createState() => _RegisterScreenState();
}

class _RegisterScreenState extends State<RegisterScreen> {
  final _name = TextEditingController(), _biz = TextEditingController(), _email = TextEditingController(), _pw = TextEditingController();
  bool _consent = false, _busy = false;
  String? _banner;
  Map<String, String> _err = {};

  @override
  void dispose() {
    for (final c in [_name, _biz, _email, _pw]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _submit() async {
    if (_busy) return;
    final err = <String, String>{
      if (_name.text.trim().isEmpty) 'owner_name': 'Wajib diisi',
      if (_biz.text.trim().isEmpty) 'business_name': 'Wajib diisi',
      if (_email.text.trim().isEmpty) 'email': 'Wajib diisi',
      if (_pw.text.isNotEmpty && _pw.text.length < 8) 'password': 'Minimal 8 karakter',
      if (_pw.text.isEmpty) 'password': 'Wajib diisi',
      if (!_consent) 'consent': 'Persetujuan wajib diberikan',
    };
    setState(() {
      _err = err;
      _banner = null;
    });
    if (err.isNotEmpty) return;
    setState(() => _busy = true);
    final app = AppScope.read(context);
    final nav = Navigator.of(context);
    try {
      await app.register({
        'owner_name': _name.text.trim(),
        'business_name': _biz.text.trim(),
        'email': _email.text.trim(),
        'password': _pw.text,
        'consent': true,
      });
      _wipeSecrets([_pw]);
      // New account -> 01.6, with the empty home underneath so Back is predictable.
      nav.popUntil((r) => r.isFirst);
      WidgetsBinding.instance.addPostFrameCallback((_) => rootNavigatorKey.currentState?.push(MaterialPageRoute(builder: (_) => const StageScreen())));
    } on NetworkFailure {
      _fail(_connectionMsg);
    } on ApiException catch (e) {
      _fail(e.message, e.fieldErrors);
    }
  }

  void _fail(String msg, [Map<String, String> fields = const {}]) {
    if (!mounted) return;
    setState(() {
      _busy = false;
      _banner = msg;
      _err = fields;
    });
  }

  @override
  Widget build(BuildContext context) {
    return ScreenFrame(
      title: 'Buat akun',
      subtitle: 'Gratis untuk fitur dasar. Siap dalam satu menit.',
      large: true,
      backLabel: 'Masuk',
      top: const Color(0xFFE4F6EB),
      maxWidth: 440,
      child: ListView(padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s16, Tok.s20, Tok.s24), children: [
        if (_banner != null) ...[Notice(_banner!), const SizedBox(height: Tok.s12)],
        LabeledField(label: 'Nama lengkap', controller: _name, hint: 'Nama pemilik', error: _err['owner_name'], autofill: const [AutofillHints.name], fieldKey: const Key('reg-name')),
        const SizedBox(height: Tok.s12),
        LabeledField(label: 'Nama usaha', controller: _biz, hint: 'Nama usahamu', error: _err['business_name'], fieldKey: const Key('reg-business')),
        const SizedBox(height: Tok.s12),
        LabeledField(label: 'Email', controller: _email, hint: 'nama@email.com', error: _err['email'], keyboard: TextInputType.emailAddress, autofill: const [AutofillHints.email], fieldKey: const Key('reg-email')),
        const SizedBox(height: Tok.s12),
        LabeledField(
            label: 'Kata sandi',
            controller: _pw,
            hint: 'Minimal 8 karakter',
            obscure: true,
            error: _err['password'],
            action: TextInputAction.done,
            autofill: const [AutofillHints.newPassword],
            onSubmitted: _submit,
            fieldKey: const Key('reg-password')),
        const SizedBox(height: Tok.s8),
        CheckboxListTile(
          contentPadding: EdgeInsets.zero,
          controlAffinity: ListTileControlAffinity.leading,
          activeColor: Tok.green,
          checkboxShape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(6)),
          value: _consent,
          onChanged: (v) => setState(() => _consent = v ?? false),
          title: Text('Saya setuju dengan Syarat Layanan dan Kebijakan Privasi', style: ts(13, FontWeight.w400, Tok.sub)),
          subtitle: _err['consent'] == null ? null : Text(_err['consent']!, style: ts(12, FontWeight.w500, Tok.error)),
        ),
        const SizedBox(height: Tok.s8),
        PrimaryButton('Buat Akun', onPressed: _submit, busy: _busy),
        LinkButton('Sudah punya akun? Masuk', onPressed: () => Navigator.of(context).maybePop()),
      ]),
    );
  }
}

/// Password recovery. There is no mail provider yet, so the token is read from the dev outbox.
class RecoveryScreen extends StatefulWidget {
  const RecoveryScreen({super.key});
  @override
  State<RecoveryScreen> createState() => _RecoveryScreenState();
}

class _RecoveryScreenState extends State<RecoveryScreen> {
  final _email = TextEditingController(), _token = TextEditingController(), _pw = TextEditingController();
  bool _busy = false, _requested = false;
  String? _banner;
  bool _bannerError = true;
  Map<String, String> _err = {};

  @override
  void dispose() {
    for (final c in [_email, _token, _pw]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _call(Future<void> Function() f) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _banner = null;
      _err = {};
    });
    try {
      await f();
    } on NetworkFailure {
      _msg(_connectionMsg, true);
    } on ApiException catch (e) {
      _msg(e.message, true, e.fieldErrors);
    }
  }

  void _msg(String m, bool error, [Map<String, String> fields = const {}]) {
    if (!mounted) return;
    setState(() {
      _busy = false;
      _banner = m;
      _bannerError = error;
      _err = fields;
    });
  }

  Future<void> _request() async {
    if (_email.text.trim().isEmpty) return setState(() => _err = {'email': 'Wajib diisi'});
    await _call(() async {
      final j = await AppScope.read(context).api.post('/auth/password-reset/request', body: {'email': _email.text.trim()});
      if (mounted) setState(() => _requested = true);
      _msg('${j['message']} Layanan email belum aktif di versi uji ini: token tercatat di backend/outbox/password_resets.jsonl.', false);
    });
  }

  Future<void> _confirm() async {
    final e = {if (_token.text.trim().isEmpty) 'token': 'Wajib diisi', if (_pw.text.length < 8) 'new_password': _pw.text.isEmpty ? 'Wajib diisi' : 'Minimal 8 karakter'};
    if (e.isNotEmpty) return setState(() => _err = e);
    await _call(() async {
      await AppScope.read(context).api.post('/auth/password-reset/confirm', body: {'token': _token.text.trim(), 'new_password': _pw.text});
      _wipeSecrets([_pw, _token]);
      if (!mounted) return;
      Navigator.of(context).pop();
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Kata sandi diperbarui. Silakan masuk.')));
    });
  }

  @override
  Widget build(BuildContext context) {
    return ScreenFrame(
      title: 'Pulihkan kata sandi',
      subtitle: 'Kirim petunjuk ke emailmu',
      maxWidth: 440,
      child: ListView(padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s16, Tok.s20, Tok.s24), children: [
        if (_banner != null) ...[Notice(_banner!, error: _bannerError), const SizedBox(height: Tok.s12)],
        LabeledField(label: 'Email', controller: _email, hint: 'nama@email.com', error: _err['email'], keyboard: TextInputType.emailAddress, action: TextInputAction.done, onSubmitted: _request),
        const SizedBox(height: Tok.s12),
        _requested ? SecondaryButton('Kirim ulang petunjuk', onPressed: _busy ? null : _request) : PrimaryButton('Kirim petunjuk', onPressed: _request, busy: _busy),
        const SizedBox(height: Tok.s24),
        Text('Sudah punya token?', style: ts(15, FontWeight.w600)),
        const SizedBox(height: Tok.s12),
        LabeledField(label: 'Token pemulihan', controller: _token, error: _err['token']),
        const SizedBox(height: Tok.s12),
        LabeledField(label: 'Kata sandi baru', controller: _pw, obscure: true, hint: 'Minimal 8 karakter', error: _err['new_password'], action: TextInputAction.done, onSubmitted: _confirm),
        const SizedBox(height: Tok.s12),
        _requested ? PrimaryButton('Simpan kata sandi baru', onPressed: _confirm, busy: _busy) : SecondaryButton('Simpan kata sandi baru', onPressed: _confirm),
      ]),
    );
  }
}
