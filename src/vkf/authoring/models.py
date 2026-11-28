from typing import Annotated, Literal, cast

from pydantic import Field, TypeAdapter

from ..model.common import AssetRef, ContractModel, Diagnostic, Id, Omittable, PositiveCount, ResourcePath
from ..model.film import Action, Entity, EntityGeometry, Segment, Shot, Source, SourceRef, ThemeId, TimeRef, Unit


class Canvas(ContractModel):
    width: PositiveCount
    height: PositiveCount
    fps: Literal[30]
    theme_id: ThemeId
    background: str | None = None


class AuthoringContext(ContractModel):
    audience: str | None = None
    goal: str | None = None
    language: str | None = None
    scope: str | None = None
    canvas: Canvas | None = None
    viewing_widths: list[PositiveCount] = Field(default_factory=list)
    records_ref: Omittable[AssetRef] = None


class ObjectPlan(ContractModel):
    id: Id
    semantic_role: str
    source_refs: list[SourceRef]


class ContextRecords(ContractModel):
    schema_version: Literal[1] = 1
    units: list[Unit] = Field(default_factory=list)
    segments: list[Segment] = Field(default_factory=list)
    objects: list[ObjectPlan] = Field(default_factory=list)
    entities: list[Entity] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)


class _Draft(ContractModel):
    schema_version: Literal[1] = 1
    context: AuthoringContext
    inputs: list[AssetRef]
    sources: list[Source]
    files: list[AssetRef]
    diagnostics: list[Diagnostic]


class ContentDraft(_Draft):
    stage: Literal["content"] = "content"
    units: list[Unit]
    terms: dict[str, str]
    open_questions: list[str]


class ExplanationParagraph(ContractModel):
    id: Id
    unit_refs: list[Id]
    text: str


class ExplanationDraft(_Draft):
    stage: Literal["explanation"] = "explanation"
    paragraphs: list[ExplanationParagraph]


class ScreenContent(ContractModel):
    entity_id: Id
    text: str | None = None
    description: str


class VisibleChange(ContractModel):
    entity_ids: list[Id]
    before: str
    after: str


class ShotPlan(ContractModel):
    id: Id
    unit_refs: list[Id]
    purpose: str
    start: TimeRef
    end: TimeRef
    entity_ids: list[Id]
    enter_intent: str
    exit_intent: str
    screen_content: list[ScreenContent]
    changes: list[VisibleChange]
    observation_intent: list[str]
    phrase_refs: list[Id]


class StoryboardDraft(_Draft):
    stage: Literal["storyboard"] = "storyboard"
    segments: list[Segment]
    objects: list[ObjectPlan]
    shots: list[ShotPlan]


class VisualAsset(EntityGeometry):
    drawing_path: Omittable[ResourcePath] = None


class AssetsVisualDraft(_Draft):
    stage: Literal["visual"] = "visual"
    scope: Literal["assets"] = "assets"
    entities: list[VisualAsset]


class TimedVisualDraft(_Draft):
    stage: Literal["visual"] = "visual"
    scope: Literal["timed"] = "timed"
    entities: list[Entity]
    actions: list[Action]
    shots: list[Shot]


type VisualDraft = Annotated[AssetsVisualDraft | TimedVisualDraft, Field(discriminator="scope")]
type AuthoringDraft = Annotated[
    ContentDraft | ExplanationDraft | StoryboardDraft | VisualDraft,
    Field(discriminator="stage"),
]

AUTHORING = TypeAdapter(cast("type[AuthoringDraft]", AuthoringDraft))
VISUAL = TypeAdapter(cast("type[VisualDraft]", VisualDraft))
