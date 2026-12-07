from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    id: int
    team_id: int
    username: str
    display_name: str
    role: str
    group_name: str = "运营一组"
    ai_daily_quota_limit: int = 30
    is_active: bool

    model_config = {"from_attributes": True}


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=6, max_length=128)
    role: Literal["admin", "operator", "editor"] = "editor"
    group_name: str = Field(default="运营一组", min_length=1, max_length=64)
    ai_daily_quota_limit: int = Field(default=30, ge=1, le=500)


class UserUpdateRequest(BaseModel):
    display_name: str | None = None
    role: Literal["admin", "operator", "editor"] | None = None
    group_name: str | None = Field(default=None, min_length=1, max_length=64)
    ai_daily_quota_limit: int | None = Field(default=None, ge=1, le=500)
    is_active: bool | None = None


class UploadUrlRequest(BaseModel):
    filename: str
    asset_type: Literal["external_viral", "raw_clip", "avatar_base", "finished", "product_image", "bgm"] = "raw_clip"
    content_type: str = "video/mp4"


class UploadUrlResponse(BaseModel):
    object_key: str
    upload_url: str
    preview_url: str | None = None
    expires_in: int = 1800


class AssetCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    asset_type: Literal["external_viral", "raw_clip", "avatar_base", "finished"] = "raw_clip"
    category: str | None = None
    product_name: str | None = None
    slot_hint: str | None = None
    object_key: str
    file_md5: str | None = None
    file_size_bytes: int = 0
    duration_sec: float | None = None
    rights_verified: bool = True
    max_concurrent_claims: int = Field(default=2, ge=1, le=5)
    tags: dict = Field(default_factory=dict)


class AssetOut(BaseModel):
    id: int
    team_id: int
    title: str
    asset_type: str
    category: str | None
    product_name: str | None = None
    slot_hint: str | None
    object_key: str
    file_md5: str | None
    file_size_bytes: int
    duration_sec: float | None
    rights_verified: bool
    status: str
    max_concurrent_claims: int
    usage_count: int
    active_claims: int = 0
    tags: dict = Field(default_factory=dict)
    first_launched_at: datetime | None
    offlined_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class PaginatedAssets(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[AssetOut]


class FrameworkOut(BaseModel):
    id: int
    category: str
    name: str
    slots_definition: dict
    description: str | None
    is_builtin: bool

    model_config = {"from_attributes": True}


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    asset_id: int
    task_mode: Literal["assigned", "open"] = "open"
    assigned_to: int | None = None
    priority_stars: int = Field(default=3, ge=1, le=5)
    production_mode: Literal["remix", "generate"] = "remix"
    prompt_template_code: str | None = None
    prompt_count: int = Field(default=6, ge=1, le=20)
    product_name: str | None = None


class TaskSubmitOutputRequest(BaseModel):
    output_asset_id: int


class TaskUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    priority_stars: int | None = Field(default=None, ge=1, le=5)
    production_mode: Literal["remix", "generate"] | None = None
    task_mode: Literal["assigned", "open"] | None = None
    assigned_to: int | None = None


class TaskOut(BaseModel):
    id: int
    team_id: int
    title: str
    description: str | None
    asset_id: int
    asset_title: str | None = None
    asset_product_name: str | None = None
    output_asset_id: int | None = None
    output_asset_title: str | None = None
    task_mode: str
    priority_stars: int = 3
    production_mode: str = "remix"
    prompt_template_code: str | None = None
    generated_prompts: list = Field(default_factory=list)
    status: str
    created_by: int
    assigned_to: int | None
    assigned_name: str | None = None
    active_asset_claims: int = 0
    max_asset_claims: int = 2
    created_at: datetime

    model_config = {"from_attributes": True}


class RemixPreflightRequest(BaseModel):
    slot_pools: dict[str, list[int]]  # 3..7 active slots e.g. {"01": [1,2], "02": [3], "03": [4]}
    requested_count: int = Field(default=5, ge=1, le=200)
    min_hamming_distance: int = Field(default=3, ge=1, le=7)
    min_total_duration_sec: float = Field(default=100.0, ge=30.0, le=300.0)
    max_total_duration_sec: float = Field(default=180.0, ge=60.0, le=600.0)
    enforce_duration_guard: bool = True
    enforce_same_product: bool = True
    min_active_slots: int = Field(default=3, ge=2, le=7)
    seed: int | None = None


class PermutationRemixRequest(BaseModel):
    candidate_asset_ids: list[int] = Field(min_length=3, max_length=20)
    requested_count: int = Field(default=5, ge=1, le=100)
    min_segments: int = Field(default=3, ge=3, le=7)
    max_segments: int | None = Field(default=None, ge=3, le=7)
    min_total_duration_sec: float = Field(default=90.0, ge=30.0, le=300.0)
    max_total_duration_sec: float = Field(default=180.0, ge=60.0, le=600.0)
    enforce_duration_guard: bool = True
    enforce_same_product: bool = True
    completely_different: bool = False
    diff_dimensions_min: int = Field(default=2, ge=2, le=5)
    diff_dimensions_max: int = Field(default=3, ge=2, le=5)
    seed: int | None = None


class Otc12SliceInput(BaseModel):
    id: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    text: str


class Otc12SemanticRequest(BaseModel):
    asr_slices: list[Otc12SliceInput] | None = None
    force: bool = False


class WorkflowStage1Request(BaseModel):
    reference_asset_id: int
    product_name: str | None = None
    product_image_url: str | None = None
    production_mode: Literal["remix", "generate"] = "remix"
    completely_different: bool = False
    variant_count: int = Field(default=3, ge=1, le=20)
    user_instruction: str = ""


class WorkflowStage2Request(BaseModel):
    reference_asset_id: int
    reverse_prompt: str
    rewritten_script: str
    product_name: str | None = None
    production_mode: Literal["remix", "generate"] = "remix"
    completely_different: bool = False
    variant_count: int = Field(default=3, ge=1, le=20)
    output_action: Literal["preview_plan", "create_batch", "create_task"] = "preview_plan"
    candidate_asset_ids: list[int] = Field(default_factory=list)
    priority_stars: int = Field(default=4, ge=1, le=5)
