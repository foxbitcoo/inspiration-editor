"""
Provider 工厂 + 全局管理器

使用方式：
    from providers import get_provider, init_provider
    
    init_provider()          # 从 .env 读取配置并初始化
    provider = get_provider()  # 获取当前 provider 实例
"""

import os
import sys
from typing import Optional
from .base import AIProvider
from .doubao import DoubaoProvider
from .openai_provider import OpenAIProvider


# 全局 provider 实例
_provider: Optional[AIProvider] = None


def load_config() -> dict:
    """
    加载配置：.env 文件 > 环境变量 > 默认值
    Key 不会硬编码在代码中
    """
    config = {}
    
    # 尝试加载 .env 文件
    env_path = os.path.join(os.path.dirname(__file__), "..", ".env")
    if os.path.exists(env_path):
        with open(env_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, _, value = line.partition('=')
                    config[key.strip()] = value.strip().strip('"').strip("'")
    
    # 项目本地 .env 优先；只在 .env 未配置时使用外部环境变量，避免旧 shell 环境污染当前项目。
    for key in ['OPENAI_API_KEY', 'OPENAI_VISION_MODEL', 'OPENAI_IMAGE_MODEL',
                'OPENAI_RESPONSES_URL', 'OPENAI_IMAGES_URL', 'OPENAI_IMAGE_QUALITY',
                'DOUBAO_API_KEY', 'DOUBAO_MODEL', 'DOUBAO_API_URL',
                'DOUBAO_IMAGE_MODEL', 'DOUBAO_IMAGES_URL', 'DOUBAO_IMAGE_SIZE',
                'DOUBAO_IMAGE_RESPONSE_FORMAT',
                'CODEX_API_KEY', 'CODEX_MODEL', 'CODEX_API_URL',
                'IMAGE2_API_KEY', 'IMAGE2_MODEL', 'IMAGE2_API_URL',
                'PROVIDER']:
        env_val = os.environ.get(key, '')
        if env_val and key not in config:
            config[key] = env_val
    
    # 默认值
    config.setdefault('PROVIDER', 'openai')
    config.setdefault('OPENAI_VISION_MODEL', 'gpt-5')
    config.setdefault('OPENAI_IMAGE_MODEL', 'gpt-image-1.5')
    config.setdefault('OPENAI_RESPONSES_URL', 'https://api.openai.com/v1/responses')
    config.setdefault('OPENAI_IMAGES_URL', 'https://api.openai.com/v1/images/generations')
    config.setdefault('OPENAI_IMAGE_QUALITY', 'medium')
    config.setdefault('DOUBAO_API_URL', 'https://ark.cn-beijing.volces.com/api/v3/responses')
    config.setdefault('DOUBAO_MODEL', 'doubao-seed-2-0-pro-260215')
    config.setdefault('DOUBAO_IMAGES_URL', 'https://ark.cn-beijing.volces.com/api/v3/images/generations')
    config.setdefault('DOUBAO_IMAGE_MODEL', 'doubao-seedream-5-0-260128')
    config.setdefault('DOUBAO_IMAGE_SIZE', '2K')
    config.setdefault('DOUBAO_IMAGE_RESPONSE_FORMAT', 'b64_json')
    
    return config


def init_provider() -> AIProvider:
    """
    初始化 AI Provider
    根据 PROVIDER 配置选择对应的实现
    """
    global _provider
    config = load_config()
    
    provider_name = config.get('PROVIDER', 'openai').lower()
    
    if provider_name == 'openai':
        openai_config = {
            'api_key': config.get('OPENAI_API_KEY', ''),
            'vision_model': config.get('OPENAI_VISION_MODEL', 'gpt-5'),
            'image_model': config.get('OPENAI_IMAGE_MODEL', 'gpt-image-1.5'),
            'responses_url': config.get('OPENAI_RESPONSES_URL', 'https://api.openai.com/v1/responses'),
            'images_url': config.get('OPENAI_IMAGES_URL', 'https://api.openai.com/v1/images/generations'),
            'image_quality': config.get('OPENAI_IMAGE_QUALITY', 'medium'),
            'model': config.get('OPENAI_VISION_MODEL', 'gpt-5'),
        }
        _provider = OpenAIProvider(openai_config)

    elif provider_name == 'doubao':
        doubao_config = {
            'api_key': config.get('DOUBAO_API_KEY', ''),
            'model': config.get('DOUBAO_MODEL', 'doubao-seed-2-0-pro-260215'),
            'api_url': config.get('DOUBAO_API_URL', 'https://ark.cn-beijing.volces.com/api/v3/responses'),
            'image_model': config.get('DOUBAO_IMAGE_MODEL', 'doubao-seedream-5-0-260128'),
            'images_url': config.get('DOUBAO_IMAGES_URL', 'https://ark.cn-beijing.volces.com/api/v3/images/generations'),
            'image_size': config.get('DOUBAO_IMAGE_SIZE', '2K'),
            'image_response_format': config.get('DOUBAO_IMAGE_RESPONSE_FORMAT', 'b64_json'),
        }
        _provider = DoubaoProvider(doubao_config)
    
    elif provider_name == 'codex':
        # 预留 CodeX provider
        raise NotImplementedError("CodeX provider 尚未实现。请在 .env 中将 PROVIDER 设为 doubao")
    
    elif provider_name == 'image2':
        # 预留 Image2 provider
        raise NotImplementedError("Image2 provider 尚未实现。请在 .env 中将 PROVIDER 设为 doubao")
    
    else:
        raise ValueError(f"不支持的 Provider: {provider_name}。可选: openai, doubao, codex, image2")
    
    print(f"[Provider] 已初始化: {_provider.name} (model={_provider.config.get('model', 'N/A')})")
    return _provider


def get_provider() -> AIProvider:
    """获取当前 provider 实例（自动初始化）"""
    global _provider
    if _provider is None:
        _provider = init_provider()
    return _provider


def get_traces() -> list:
    """获取最近的 API 调用 trace 记录"""
    p = get_provider()
    return p.get_traces()
