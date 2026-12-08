"""
日志配置模块
统一管理项目的日志输出
"""

import logging
import logging.handlers
import sys
from pathlib import Path


def setup_logger(
    name: str = "downloadkit",
    level: int = logging.INFO,
    log_file: str = None,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5
) -> logging.Logger:
    """
    配置日志记录器
    
    Args:
        name: 日志记录器名称
        level: 日志级别
        log_file: 日志文件路径（可选）
        max_bytes: 单日志文件上限，超了轮转（默认 5MB）
        backup_count: 保留的轮转备份份数（默认 5）
    
    Returns:
        配置好的日志记录器
    """
    logger = logging.getLogger(name)
    
    # 避免重复添加处理器
    if logger.handlers:
        return logger
    
    logger.setLevel(level)
    
    # 创建格式化器
    formatter = logging.Formatter(
        fmt='%(asctime)s [%(name)s] %(levelname)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    # 控制台处理器
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    
    # 文件处理器（可选）
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        
        # 轮转：单文件超 max_bytes 切一份，保留 backup_count 份，防长跑膨胀
        file_handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=max_bytes, backupCount=backup_count,
            encoding='utf-8')
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    
    return logger


def get_logger(name: str) -> logging.Logger:
    """
    获取子日志记录器
    
    Args:
        name: 模块名称
    
    Returns:
        子日志记录器
    """
    return logging.getLogger(f"downloadkit.{name}")


# 默认日志记录器
default_logger = setup_logger()
