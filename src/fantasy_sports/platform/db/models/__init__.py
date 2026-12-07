"""
Importing this module registers every model on Base.metadata - required
for Alembic autogenerate to see the full schema, and for
Base.metadata.create_all() in scripts/init_db.py.
"""

from fantasy_sports.platform.db.models.core import (  # noqa: F401
    User,
    Universe,
    League,
    ImportedScoringItem,
    LeagueSettingChange,
    LeagueSettingVote,
    DraftResetRequest,
    DraftResetVote,
    LeagueUniverse,
    Team,
    Conference,
    RealTeam,
    Player,
    DefenseGroup,
    DraftableAsset,
    RosterSlotDefinition,
    Draft,
    DraftPick,
    AuctionDraft,
    AuctionTeamBudget,
    AuctionRound,
    AuctionBid,
    RosterEntry,
    Week,
    LineupEntry,
    Game,
    WeeklyMatchup,
    LeagueSeries,
    SeriesDailyGame,
    TeamPeckingOrder,
    WeeklyTeamScore,
    SimulatorGame,
    SimulatorEvent,
    SimulatorReveal,
    BankedCredit,
    WeeklyRedraftSettings,
    WeeklyContest,
    WeeklyContestPairing,
    WeeklyPlayerSalary,
    WeeklyContestEntry,
    WeeklyContestSlot,
)
from fantasy_sports.platform.db.models.chat import ChatMessage, ChatReadMarker  # noqa: F401
from fantasy_sports.platform.db.models.billing import BillingEvent, UserSubscription  # noqa: F401
from fantasy_sports.platform.db.models.ncaab_windows import NcaabWindow, NcaabWindowPlan  # noqa: F401
from fantasy_sports.platform.db.models.offline_draft import (  # noqa: F401
    OfflineDraftSession,
    OfflineTeamClaim,
    OfflineDraftPick,
    OfflineAuctionLot,
    OfflineBidEvent,
    OfflineAuditLog,
)
from fantasy_sports.sports.football.models import (  # noqa: F401
    Play,
    PlayCredit,
    WeeklyPlayerScore,
    WeeklyRealTeamEpaTotal,
)
from fantasy_sports.sports.hockey.models import (  # noqa: F401
    NhlStandingsSnapshot,
    PlayerGameToi,
    Shot,
    ShotCredit,
)
