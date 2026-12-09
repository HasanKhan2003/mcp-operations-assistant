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


class ManagerTerm(BaseModel):
    emp_no: int
    name: str
    from_date: str
    to_date: str | None


class DepartmentManagers(BaseModel):
    dept_no: str
    department: str
    managers: list[ManagerTerm] = Field(description="Every manager of the department, oldest first")


class EmployeeManager(BaseModel):
    emp_no: int
    employee_name: str
    on_date: str
    dept_no: str = Field(description="The employee's department on on_date")
    department: str
    manager: ManagerTerm | None = Field(description="That department's manager on on_date; null if none recorded")
    is_own_manager: bool = Field(description="True when the employee was the department's manager on that date")


class SalaryGroup(BaseModel):
    group: str
    dept_no: str | None = None
    employees: int
    min_salary: int
    avg_salary: int = Field(description="Mean, rounded to a whole number")
    max_salary: int


class SalarySummary(BaseModel):
    as_of: str
    group_by: Literal["department", "title"]
    dept_no: str | None = Field(description="Department filter applied, if any")
    groups: list[SalaryGroup]
    overall: SalaryGroup = Field(description="All employees covered by this summary")


class HiringYear(BaseModel):
    year: int
    hired: int
    still_employed: int = Field(description="Of those hired that year, how many were still employed on 2002-08-01")


class HiringSummary(BaseModel):
    dept_no: str | None = Field(description="Department filter: employees whose first assignment was there")
    department: str | None
    from_year: int
    to_year: int
    total_hired: int
    years: list[HiringYear]


class TransferResponse(BaseModel):
    status: Literal["preview", "applied"] = Field(
        description="preview: nothing has changed yet. applied: the transfer is saved."
    )
    emp_no: int
    employee_name: str
    from_dept_no: str
    from_department: str
    to_dept_no: str
    to_department: str
    effective_date: str
    changes: list[str] = Field(description="The database changes, in plain words")
    confirm_token: str | None = Field(None, description="Preview only: pass back unchanged to apply this transfer")
    expires_at: str | None = Field(None, description="Preview only: the token stops working after this time (UTC)")
    audit_id: int | None = Field(None, description="Applied only: id of the audit_log entry recording the change")
    next_step: str
