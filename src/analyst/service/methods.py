"""Собирает все команды службы: модули регистрируют себя при импорте."""

from analyst.service import (  # noqa: F401
    m_agent,
    m_diag,
    m_analysis,
    m_dashboard,
    m_file,
    m_app,
    m_knowledge,
    m_mcp,
    m_model,
    m_source,
    m_stubs,
    m_table,
)
