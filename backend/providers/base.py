"""
AI Provider 抽象基类
所有生图/分析/匹配 provider 必须实现此接口
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
from datetime import datetime
import time


@dataclass
class AnalysisResult:
    """图片分析结果（统一数据结构）"""
    content: List[str]           # 内容类型标签
    style: List[str]             # 风格特征标签
    scene: List[str]             # 场景识别标签
    directions: List[Dict[str, str]]  # 可改造方向
    quality: Dict[str, Any]      # 质量评估
    raw_text: str = ""           # 原始模型输出


@dataclass
class SkillMatchResult:
    """Skill 匹配结果（统一数据结构）"""
    skill_id: str
    name: str
    score: int                   # 0-100
    reason: str
    tags: List[str]
    prompt_template: str = ""
    difficulty: str = "中等"


@dataclass
class GenerateResult:
    """生图结果（统一数据结构）"""
    success: bool
    image_url: str = ""
    prompt_used: str = ""
    error: str = ""


@dataclass
class TraceLog:
    """单次 API 调用的 trace 记录"""
    provider: str
    operation: str               # analyze | match | generate
    start_time: float
    end_time: float = 0
    request_summary: str = ""    # 请求摘要（不记录完整图片 base64）
    response_summary: str = ""   # 响应摘要
    success: bool = True
    error: str = ""
    
    @property
    def duration_ms(self) -> float:
        return (self.end_time - self.start_time) * 1000
    
    def to_dict(self) -> Dict:
        return {
            "provider": self.provider,
            "operation": self.operation,
            "timestamp": datetime.fromtimestamp(self.start_time).isoformat(),
            "duration_ms": round(self.duration_ms, 1),
            "request": self.request_summary,
            "response": self.response_summary,
            "success": self.success,
            "error": self.error,
        }


class AIProvider(ABC):
    """
    AI Provider 抽象基类
    
    子类需实现三个核心方法：
    - analyze_image(): 视觉分析图片
    - match_skills(): 基于分析结果匹配 Skill
    - generate_image(): 生图
    """
    
    def __init__(self, config: Dict[str, str]):
        self.config = config
        self.traces: List[TraceLog] = []  # 调用 trace 记录
    
    @property
    def name(self) -> str:
        raise NotImplementedError
    
    # ---------- 核心接口 ----------
    
    @abstractmethod
    async def analyze_image(self, image_base64: str) -> AnalysisResult:
        """分析图片，返回内容/风格/场景标签"""
        ...
    
    @abstractmethod
    async def match_skills(self, analysis: AnalysisResult, skills: List[Dict], top_k: int = 5) -> List[SkillMatchResult]:
        """基于图片分析结果，从 Skill 池中匹配推荐"""
        ...
    
    @abstractmethod
    async def generate_image(self, prompt: str, image_base64: str = "", size: str = "1024x1024") -> GenerateResult:
        """生图"""
        ...
    
    # ---------- Trace ----------
    
    def _start_trace(self, operation: str, request_summary: str = "") -> int:
        """开始一次 trace，返回 trace 索引"""
        trace = TraceLog(
            provider=self.name,
            operation=operation,
            start_time=time.time(),
            request_summary=request_summary,
        )
        self.traces.append(trace)
        return len(self.traces) - 1
    
    def _end_trace(self, trace_idx: int, response_summary: str = "", success: bool = True, error: str = ""):
        """结束一次 trace"""
        if trace_idx < len(self.traces):
            self.traces[trace_idx].end_time = time.time()
            self.traces[trace_idx].response_summary = response_summary
            self.traces[trace_idx].success = success
            self.traces[trace_idx].error = error
    
    def get_traces(self) -> List[Dict]:
        """获取所有 trace 记录"""
        return [t.to_dict() for t in self.traces]
    
    def clear_traces(self):
        """清空 trace"""
        self.traces.clear()
