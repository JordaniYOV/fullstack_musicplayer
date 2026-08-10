from dataclasses import dataclass
from enum import Enum

from app.logging_config import get_logger

logger = get_logger("app.core.services.role_scope", service="RoleScopeService")


class Scope(str, Enum):
    """Permission scopes. Pure data, no business logic"""

    # ===== SYSTEM =====
    SYSTEM_INFRA = "system:infra"
    SYSTEM_CONFIG = "system:config"
    SYSTEM_LOGS = "system:logs"
    SYSTEM_METRICS = "system:metrics"
    
    # ===== ADMIN =====
    ADMIN_USERS_READ = "admin:users:read"
    ADMIN_USERS_UPDATE = "admin:users:update"
    ADMIN_USERS_DELETE = "admin:users:delete"
    ADMIN_ARTISTS_VERIFY = "admin:creators:verify"
    ADMIN_ARTISTS_DELETE = "admin:creators:delete"
    ADMIN_ALBUMS_DELETE = "admin:albums:delete"
    ADMIN_TRACKS_DELETE = "admin:tracks:delete"
    ADMIN_CHARTS_BACKFILL = "admin:charts:backfill"
    ADMIN_HEALTH_READ = "admin:health:read"
    
    # ===== ARTIST =====
    CREATOR_PROFILE_READ = "CREATOR:profile:read"
    CREATOR_PROFILE_UPDATE = "CREATOR:profile:update"
    CREATOR_ALBUMS_CREATE = "CREATOR:albums:create"
    CREATOR_ALBUMS_UPDATE = "CREATOR:albums:update"
    CREATOR_ALBUMS_DELETE = "CREATOR:albums:delete"
    CREATOR_TRACKS_CREATE = "CREATOR:tracks:create"
    CREATOR_TRACKS_UPDATE = "CREATOR:tracks:update"
    CREATOR_TRACKS_DELETE = "CREATOR:tracks:delete"
    CREATOR_ANALYTICS_READ = "CREATOR:analytics:read"
    
    # ===== USER =====
    USER_PROFILE_READ = "user:profile:read"
    USER_PROFILE_UPDATE = "user:profile:update"
    USER_PROFILE_DELETE = "user:profile:delete"
    USER_LIBRARY_READ = "user:library:read"
    USER_LIBRARY_WRITE = "user:library:write"
    USER_FOLLOW_WRITE = "user:follow:write"
    USER_PLAYLISTS_READ = "user:playlists:read"
    USER_PLAYLISTS_WRITE = "user:playlists:write"
    USER_PLAYLISTS_TRACKS_WRITE = "user:playlists:tracks:write"
    USER_PLAY_WRITE = "user:play:write"
    USER_HISTORY_READ = "user:history:read"
    USER_SEARCH_READ = "user:search:read"
    
    # ===== GUEST =====
    CATALOG_READ = "catalog:read"
    CHARTS_READ = "charts:read"
    SEARCH_READ = "search:read"
    STREAM_READ = "stream:read"
    
    @classmethod
    def from_string(cls, value: str) -> "Scope":
        try:
            return cls(value)
        except ValueError:
            logger.warning("invalid_scope", extra={"scope": value})
            raise ValueError(f"Invalid scope: {value}")
        

@dataclass(frozen=True)
class RoleConfig:
    name: str
    scope_patterns: set[str]
    description: str = ""

class RoleScopeSevice:
    """Maps roles to scopes. Can be loaded from DB, file, or env."""
    
    _CONFIG = {
        "guest": RoleConfig(
            name="guest",
            scope_patterns={"catalog:*", "charts:*", "search:*", "stream:*"},
            description="Unauthenticated user",
        ),
        "user": RoleConfig(
            name="user",
            scope_patterns={
                "user:*",
                "catalog:*", "charts:*", "search:*", "stream:*",
            },
        ),
        "creator": RoleConfig(
            name="creator",
            scope_patterns={
                "creator:*",
                "user:*",
                "catalog:*", "charts:*", "search:*", "stream:*",
            },
        ),
        "admin": RoleConfig(
            name="admin",
            scope_patterns={"*"},
            description="Full access",
        ),
    }
    
    @classmethod
    def get_scopes(cls, role: str) -> set[Scope]:
        """Resolve wildcard patterns to concrete scopes."""
        config = cls._CONFIG.get(role)
        if not config:
            logger.debug("role_unknown", extra={"role": role})
            return set()
        
        result: set[Scope] = set()

        for pattern in config.scope_patterns:
            if pattern == "*":
                return set(Scope)
            
            if pattern.endswith(":*"):
                prefix = pattern[:-2]
                result.update(
                    s for s in Scope if s.value.startswith(f"{prefix}:"))
            else:
                try: 
                    result.add(Scope.from_string(pattern))
                except ValueError: 
                    continue
        
        logger.debug(
            "scopes_resolved",
            extra={"role": role, "scope_count": len(result)},
        )
        return result
    
    @classmethod
    def has_permission(cls, role: str, required: Scope | set[Scope]) -> bool:
        """Check if role has required scope(s)."""
        role_scopes = cls.get_scopes(role)
        required_set = {required} if isinstance(required, Scope) else required
        granted = required_set.issubset(role_scopes)
        if not granted:
            logger.warning(
                "permission_denied",
                extra={
                    "role": role,
                    "required": [s.value for s in required_set],
                },
            )
        return granted
    
    @classmethod
    def add_role(cls, name: str, patterns: set[str]) -> None:
        """Dynamic role creation (e.g., from admin panel)."""
        cls._CONFIG[name] = RoleConfig(name=name, scope_patterns=patterns)
        logger.info("role_added", extra={"role": name, "pattern_count": len(patterns)})