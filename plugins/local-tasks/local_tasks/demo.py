"""A disposable project, built exclusively via the same operations as real agents."""
from .catalog import Catalog


def example(root):
    catalog = Catalog(root)
    catalog.create("WEB", "Оформление заказа", actor="planner")
    db = catalog.open("WEB", "planner")

    def add(title, body, *parents, priority="normal"):
        return db.create_task("WEB", title, description=body, priority=priority,
                              depends_on=list(parents))["key"]

    schema = add("Описать контракт заказа", "Зафиксировать поля товара, количество и адрес доставки.")
    tariffs = add("Подготовить тарифы доставки", "Согласовать границу бесплатной доставки в рублях.")
    api = add("Реализовать создание заказа", "Принять заказ, проверить входные данные и вернуть итог с доставкой.",
              schema, tariffs, priority="high")
    ui = add("Собрать форму заказа", "Связать поля формы с контрактом, вывести ошибки у соответствующих полей.",
             schema, priority="high")
    smoke = add("Проверить оформление заказа", "Пройти путь от корзины до подтверждения со всеми вариантами доставки.",
                api, ui, priority="urgent")
    limits = add("Проверить граничные суммы", "Сверить расчёт на границе бесплатной доставки.", tariffs, priority="high")
    docs = add("Обновить примеры API", "Добавить по одному примеру запроса и ответа.", schema)
    add("Подготовить релиз", "Приложить итоговые проверки и список изменений.", smoke, limits, docs)
    add("Сверить тексты ошибок", "Убрать технические коды из сообщений для покупателя.", priority="low")

    db.claim_task(key=schema, actor="analyst")
    db.publish_artifact(schema, 2, "order.json", text='{"sku":"paper","qty":2}\n',
                        media_type="application/json", actor="analyst")
    db.publish_artifact(schema, 2, "order.json", expected_revision=1, actor="analyst",
                        text='{\n  "sku": "paper",\n  "qty": 2,\n  "address": "ул. Мира, 18"\n}\n',
                        media_type="application/json")
    db.report_task(schema, 2, "Согласованы sku, qty и обязательный адрес.", "Пример прошёл проверку схемы.",
                   actor="analyst")

    db.claim_task(key=tariffs, actor="api-dev")
    db.publish_artifact(tariffs, 2, "tariffs.json", text='{"minimum":3000,"fee":250,"currency":"RUB"}\n',
                        media_type="application/json", actor="api-dev")
    db.report_task(tariffs, 2, "Доставка стоит 250 ₽, от 3 000 ₽ бесплатно.", "Проверены значения 2 999 и 3 000 ₽.",
                   actor="api-dev")

    db.claim_task(key=api, actor="api-dev")
    db.publish_artifact(api, 2, "response.json", media_type="application/json", actor="api-dev",
                        text='{\n  "id": "ord_104",\n  "subtotal": 2750,\n  "delivery": 250,\n  "total": 3000\n}\n')
    db.publish_artifact(api, 2, "checks.txt", text="OK  POST /orders\nOK  Invalid qty\nOK  Empty address\n",
                        actor="api-dev")
    db.report_task(api, 2, "POST /orders принимает заказ и возвращает итоговую сумму.",
                   "Пройдены 3 проверки обработчика.", actor="api-dev", outcome="review",
                   next_step="Сверить расчёт доставки и ответ при пустом адресе.", to_agent="qa-runner")

    db.claim_task(key=ui, actor="ui-dev")
    db.add_comment(ui, "Для мобильной формы проверяю перенос длинного адреса.", actor="ui-dev")
    db.claim_task(key=limits, actor="test-gen")
    db.publish_artifact(limits, 2, "cases.csv", media_type="text/csv", actor="test-gen",
                        text="subtotal,delivery\n2999,250\n3000,0\n3001,0\n")
    db.report_task(limits, 2, "Подготовлены три случая для проверки порога в 3 000 ₽.",
                   "Проверены ожидаемые суммы по tariffs.json.", actor="test-gen",
                   outcome="handoff", next_step="Сравнить ответы сервиса с cases.csv.", to_agent="qa-runner")
    return db
