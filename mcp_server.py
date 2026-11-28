from mcp.server.mcpserver import MCPServer

from database.relational import init_relational_db
from database.relational import submit_leave_request as _submit_leave_request
from database.vector import init_vector_db
from database.vector import vector_search_hr_policy as _vector_search_hr_policy

mcp = MCPServer("clerk")


@mcp.tool()
def vector_search_hr_policy(query: str) -> str:
    """Search the HR policy vector database for rules, allowances, and benefits."""
    return _vector_search_hr_policy(query)


@mcp.tool()
def submit_leave_request(employee_id: str, leave_type: str, start_date: str, total_days: int) -> str:
    """Submit a leave request for an employee in the SQL database."""
    return _submit_leave_request(employee_id, leave_type, start_date, total_days)


if __name__ == "__main__":
    init_relational_db()
    init_vector_db()
    mcp.run(transport="stdio")
