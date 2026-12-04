/// Daily chat quota of a business (F14). Reset time is shown in the device's local time.
class Quota {
  Quota({required this.limit, required this.used, required this.remaining, required this.resetAt});
  final int? limit, remaining;
  final int used;
  final DateTime resetAt;
  factory Quota.fromJson(Map<String, dynamic> j) => Quota(
      limit: (j['limit'] as num?)?.toInt(),
      used: (j['used'] as num?)?.toInt() ?? 0,
      remaining: (j['remaining'] as num?)?.toInt(),
      resetAt: DateTime.parse(j['reset_at'] as String).toLocal());
  bool get exhausted => remaining != null && remaining! <= 0;
  String get resetText {
    String two(int n) => n.toString().padLeft(2, '0');
    final r = resetAt;
    return '${r.day}/${r.month} ${two(r.hour)}.${two(r.minute)}';
  }
}

/// Cached controllers stop timers here when the business or account changes.
abstract interface class Closable {
  void close();
}
