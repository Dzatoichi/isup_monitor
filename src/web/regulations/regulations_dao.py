from datetime import date
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from .regulations_models import Regulation
from .regulations_schemas import TrafficRules, SMR_REQUIRED_ROLES


class RegulationDAO:
    @staticmethod
    def applicable(session, day):
        """Выбирает последнюю по дате версию правил, которая уже вступила в силу."""
        return session.scalar(select(Regulation).where(Regulation.effective_on <= day)
                              .order_by(Regulation.effective_on.desc(), Regulation.id.desc()).limit(1))

    @staticmethod
    def ensure_applicable(session, day):
        """При отсутствии версии создаёт начальные правила ТЗ и возвращает применимую версию."""
        regulation = RegulationDAO.applicable(session, day)
        if regulation:
            return regulation
        statement = insert(Regulation).values(
            version="ТЗ v3 (предварительные)", effective_on=date.min, rules=TrafficRules().model_dump()
        ).on_conflict_do_nothing(index_elements=[Regulation.version])
        session.execute(statement)
        return RegulationDAO.applicable(session, day)

    @staticmethod
    async def get_all(session):
        return (await session.scalars(select(Regulation).order_by(Regulation.effective_on.desc(), Regulation.id.desc()))).all()

    @staticmethod
    async def create(session, version, effective_on, rules):
        """Сохраняет новую версию правил. Изменение порогов не переписывает прошлые версии."""
        validated = TrafficRules.model_validate(rules).model_dump()
        # Новая версия регламента не должна терять согласованные генеральные роли.
        roles = validated["required_roles_by_stage"].setdefault("СМР", [])
        validated["required_roles_by_stage"]["СМР"] = list(dict.fromkeys([*roles, *SMR_REQUIRED_ROLES]))
        session.add(Regulation(version=version, effective_on=effective_on, rules=validated))
        await session.commit()
