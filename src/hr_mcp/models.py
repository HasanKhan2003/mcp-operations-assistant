"""Result shapes returned by the tools.

Each tool returns one of these models. The SDK publishes the model as the
tool's ``outputSchema`` and sends the result both as structured content and
as JSON text. Dates are ISO strings. A ``to_date`` of ``None`` means the
record is still current.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PersonRef(BaseModel):
    emp_no: int
    name: str


class ManagerRef(PersonRef):
    since: str


class Department(BaseModel):
    dept_no: str
    name: str
    headcount: int = Field(description="Employees assigned to the department on the as_of date")
    manager: ManagerRef | None = Field(description="Manager on the as_of date")


class DepartmentList(BaseModel):
    as_of: str
    departments: list[Department]


class EmployeeSummary(BaseModel):
    emp_no: int
    name: str
    gender: Literal["M", "F"]
    hire_date: str
    status: Literal["current", "former"]
    dept_no: str = Field(description="Current department, or last department for former employees")
    department: str
    title: str | None = Field(description="Current title, or last title for former employees")
    left_on: str | None = Field(description="Date a former employee's last assignment ended; null if current")


class EmployeePage(BaseModel):
    total_count: int = Field(description="Matches across all pages")
    returned: int
    next_cursor: str | None = Field(description="Pass to the same tool with the same arguments for the next page")
    employees: list[EmployeeSummary]


class DepartmentAssignment(BaseModel):
    dept_no: str
    department: str
    from_date: str
    to_date: str | None


class TitleRecord(BaseModel):
    title: str
    from_date: str
    to_date: str | None


class SalaryRecord(BaseModel):
    salary: int
    from_date: str
    to_date: str | None


class EmployeeDetail(BaseModel):
    emp_no: int
    first_name: str
    last_name: str
    gender: Literal["M", "F"]
    birth_date: str
    hire_date: str
    status: Literal["current", "former"]
    left_on: str | None
    current_dept_no: str | None
    current_department: str | None
    current_title: str | None
    current_salary: int | None
    departments: list[DepartmentAssignment]
    titles: list[TitleRecord]
    salaries: list[SalaryRecord]


class DepartmentMember(BaseModel):
    emp_no: int
    name: str
    title: str | None = Field(description="Title held on the as_of date")
    in_department_since: str


class DepartmentMemberPage(BaseModel):
    dept_no: str
    department: str
    as_of: str
    total_count: int
    returned: int
    next_cursor: str | None
    employees: list[DepartmentMember]
