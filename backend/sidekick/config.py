"""Provider configuration. Keys come from the environment only (server side); never logged."""
import os
from dataclasses import dataclass, field

CONFIG_REV = "tds-1"  # bump when prompts/contract change: part of the analysis cache key


DEEPSEEK_DEFAULT_MODEL = "deepseek-flash"


@dataclass(frozen=True)
class Settings:
    live_flag: bool = False
    anthropic_key: str = field(default="", repr=False)
    tavily_key: str = field(default="", repr=False)
    deepseek_key: str = field(default="", repr=False)
    provider_pref: str = ""  # SIDEKICK_PROVIDER: "deepseek" | "anthropic" | "" (auto)
    model: str = ""  # no built-in default: the owner names the production model (PRD section 7)
    timeout_s: float = 60.0
    max_tokens: int = 2000
    max_offers: int = 8

    @property
    def use_deepseek(self) -> bool:
        if self.provider_pref:
            return self.provider_pref == "deepseek"
        return bool(self.deepseek_key)

    @property
    def model_name(self) -> str:
        return self.model or (DEEPSEEK_DEFAULT_MODEL if self.use_deepseek else "")

    @property
    def live_enabled(self) -> bool:
        # only on purpose (SIDEKICK_LIVE=1) AND server-side credentials AND a model
        keys = bool(self.deepseek_key) if self.use_deepseek else bool(self.anthropic_key) and bool(self.tavily_key)
        return self.live_flag and keys and bool(self.model_name)

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        return cls(live_flag=e("SIDEKICK_LIVE") == "1", anthropic_key=e("ANTHROPIC_API_KEY", ""),
                   tavily_key=e("TAVILY_API_KEY", ""), deepseek_key=e("DEEPSEEK_API_KEY", ""),
                   provider_pref=(e("SIDEKICK_PROVIDER") or "").strip().lower(), model=(e("SIDEKICK_MODEL") or "").strip(),
                   timeout_s=float(e("SIDEKICK_TIMEOUT_S") or 60))
