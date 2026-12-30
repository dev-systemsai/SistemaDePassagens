from datetime import timedelta

from app import DEMO_PASSWORD, amount, audit, insert, now, one, password_hash, update
from registries import PARAMETERS


def populate():
    if one("SELECT 1 FROM usuarios LIMIT 1") or one("SELECT 1 FROM csb01000 LIMIT 1"):
        return
    password = password_hash(DEMO_PASSWORD)
    for login, name, profile in (("admin", "Administração", "admin"), ("operador", "Operador ATAC", "operador")):
        insert("usuarios", dict(login=login, nome=name, senha=password, perfil=profile))
    date = now().date()
    companies = (
        (1, "ATAC", "Associação de Transportes de Castanhal", "Castanhal", ("Belém", "Santa Izabel", "Combo Castanhal / Belém")),
        (2, "Rota Norte", "Rota Norte Transportes", "Ananindeua", ("Marituba", "Benevides", "Mosqueiro")),
    )
    for branch, brand, name, city, destinations in companies:
        tenant = insert("csb01000", dict(B01_Nome_Fantasia=brand, B01_Razao_Social=name,
                                B01_Cidade=city, B01_UF="PA", B01_Endereco="Rua da Estação, 100",
                                B01_CEP=68745000 if branch == 1 else 67030000, B01_Telefone="(91) 3000-0000"))
        if branch == 1:
            operator = one("SELECT id FROM usuarios WHERE login = 'operador'")
            insert("usuario_empresa", dict(usuario=operator["id"], empresa=tenant))
        insert("csb01i00", {"B01i_Empresa": tenant})
        for code, (value, description) in PARAMETERS.items():
            insert("csa01000", dict(A01_Filial=tenant, A01_Identificacao=code, A01_Tipo="2" if code == "P010_VALPASSPROM" else "1",
                                    A01_Conteudo=value, A01_Descricao=description))
        routes = []
        for position, (destination, price) in enumerate(zip(destinations, (20, 10, 15))):
            route = insert("ROTA", dict(ROT_Empresa=tenant, ROT_Descricao=destination, ROT_Valor=price,
                                ROT_Situacao="Ativo", ROT_Promocao="S" if position == 2 else "N", **audit("ROT", "admin", True)))
            routes.append(route)
        people = {}
        for table, prefix, names in (
            ("MOTORISTA", "MOT", ("Carlos Almeida", "Marcos Ferreira")),
            ("COBRADOR", "COB", ("Ana Souza", "Bruno Costa")),
            ("PROPRIETARIO", "PRO", ("Rafael Oliveira", "Luciana Ramos")),
        ):
            for position, person in enumerate(names, 1):
                people[prefix, position] = insert(table, {f"{prefix}_Empresa": tenant, f"{prefix}_Nome": person,
                               f"{prefix}_Cidade": city, f"{prefix}_UF": "PA", f"{prefix}_Situacao": "Ativo",
                               **audit(prefix, "admin", True)})
        prefix = "BB" if branch == 1 else "RN"
        permits = {}
        for vehicle, person in ((14, 2), (15, 1), (16, 1), (17, 2)):
            code = f"{prefix}/{vehicle:03d}"
            permits[vehicle] = insert("AUTORIZACAO", dict(AUT_Empresa=tenant, AUT_Numero=code, AUT_CodgMotorista=people["MOT", person],
                                       AUT_CodgCobrador=people["COB", person], AUT_CodgProprietario=people["PRO", person], AUT_QtdeVagas=15,
                                       AUT_PlacaCarro=f"DEB{vehicle:04d}", AUT_Situacao="Ativo", **audit("AUT", "admin", True)))
        records = {}
        for table, pre, descriptions in (("CATEGORIA", "CAT", ("Venda de passagens", "Despesas operacionais")),
                                          ("CONTA", "CON", ("Caixa da bilheteria", "Conta bancária")),
                                          ("MOTIVO", "MTV", ("Manutenção do veículo", "Pendência documental"))):
            for code, description in enumerate(descriptions, 1):
                records[pre, code] = insert(table, {f"{pre}_EMPRESA": tenant, f"{pre}_DESCRICAO": description,
                               f"{pre}_SITUACAO": "Ativo"})
        update("csa01000", {"A01_Conteudo": str(records["CAT", 1])},
               A01_Filial=tenant, A01_Identificacao="P006_CAT_PADRAO")
        insert("MCAIXA", dict(MCA_EMPRESA=tenant, MCA_DATA_MOVTO=date.isoformat(), MCA_CODG_CONTA=records["CON", 1],
                              MCA_TIPO_MOVTO="E", MCA_VALOR=120, MCA_DESCRICAO="Suprimento de caixa",
                              MCA_SITUACAO="Ativo", MCA_CATEGORIA=records["CAT", 2], MCA_TRANSFERENCIA="N", **audit("MCA", "admin", True)))
        insert("SUSPENSAO", dict(SUS_Empresa=tenant, SUS_CodgAutorizacao=permits[17],
                                 SUS_TipoPessoa=4, SUS_Data=(date-timedelta(days=8)).isoformat(), SUS_QtdeDias=2,
                                 SUS_DataFimSupensao=(date-timedelta(days=7)).isoformat(), SUS_CodgMotSupensao=records["MTV", 1],
                                 SUS_Observacao="Revisão programada", SUS_Situacao="Ativo", **audit("SUS", "admin", True)))
        number = 184359
        schedule = (
            (43082, 0, "170000", 15, 1, "Liberado", (1, 2, 4, 3), 1),
            (43081, 0, "153000", 14, 2, "Aberto", (), 0),
            (43080, 0, "141500", 16, 1, "Fechado", (1, 1, 2, 2, 4, 1), 0),
            (43079, 0, "123000", 17, 2, "Cancelado", (), 0),
            (43078, 0, "101500", 14, 2, "Fechado", (1, 2, 4), 0),
            (43077, 1, "144500", 16, 1, "Fechado", (1, 1, 2, 4, 3, 1, 1, 2), 0),
            (43076, 2, "141500", 15, 1, "Fechado", (1, 2, 1, 2, 3), 0),
            (43075, 3, "131000", 14, 2, "Fechado", (1, 1, 2, 1, 1, 4, 2, 1, 3, 1), 0),
            (43074, 4, "120000", 15, 1, "Fechado", (1, 2, 1, 4, 1, 3), 0),
            (43073, 5, "105000", 16, 1, "Fechado", (1, 4, 1, 1, 3, 1, 1, 1, 2), 0),
            (43072, 6, "093000", 15, 1, "Fechado", (1, 1, 2, 1), 0),
        )
        for control, days, hour, vehicle, person, state, payments, reservations in reversed(schedule):
            travel_day = (date-timedelta(days=days)).isoformat()
            prices = [(20 if pay != 3 else 0, {2: 0.50, 4: 3}.get(pay, 0)) for pay in payments]
            total = sum(amount(gross)-amount(fee) for gross, fee in prices)
            insert("HPASSAGEM", dict(HPA_Empresa=tenant, HPA_Controle=control, HPA_Data=travel_day,
                                     HPA_HoraInicio=hour, HPA_HoraSaida=hour, HPA_CodgAutorizacao=permits[vehicle],
                                     HPA_CodgMotorista=people["MOT", person], HPA_CodgCobrador=people["COB", person], HPA_QtdeVagas=15,
                                     HPA_QtdeVagasReser=reservations, HPA_QtdeVagasDisp=15-reservations,
                                     HPA_QtdePassVendidas=len(payments), HPA_TaxaAssociacao=20 if state != "Cancelado" else 0,
                                     HPA_TaxaAdicional=10 if state != "Cancelado" else 0, HPA_ValorMovimento=float(total),
                                     HPA_Situacao=state, HPA_NomeCobrador=("Ana Souza", "Bruno Costa")[person-1],
                                     HPA_NomeMotorista=("Carlos Almeida", "Marcos Ferreira")[person-1],
                                     HPA_Observacao="Embarque na plataforma principal." if state == "Liberado" else "",
                                     **audit("HPA", "operador", True)))
            for seq, (pay, (gross, fee)) in enumerate(zip(payments, prices), 1):
                number += 1
                info = audit("DPA", "operador", True)
                info.update(DPA_DataInc=travel_day, DPA_HoraInc=hour)
                insert("DPASSAGEM", dict(DPA_Empresa=tenant, DPA_Controle=control, DPA_Sequencia=seq,
                                         DPA_NoPassagem=number, DPA_TipoPassagem=2 if pay == 3 else 1, DPA_CodgRota=routes[0],
                                         DPA_ValorPassagem=gross, DPA_FormaPagto=pay, DPA_TxCartao=fee,
                                         DPA_ValorPagar=gross-fee, DPA_Situacao="Emitida", **info))
        update("csa01000", {"A01_Conteudo": str(number)}, A01_Filial=tenant, A01_Identificacao="P001_NOPASSAGEM")
        insert("RPASSAGEM", dict(RPA_Empresa=tenant, RPA_Descricao="Passagem padrão", RPA_Valor=20,
                                 RPA_ValorPagar=20, RPA_Situacao="Ativo", RPA_FormaPagto=1, RPA_TipoPassagem=1))
    for code, label in (("1", "Dinheiro"), ("2", "Cartão"), ("3", "Isento"), ("4", "Parceiro")):
        insert("csa12000", dict(A12_Tabela="FP", A12_Codigo=code, A12_Descricao=label, A12_Descricao_Grande=label))
