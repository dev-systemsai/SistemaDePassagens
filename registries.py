from dataclasses import dataclass

@dataclass(frozen=True)
class Field:
    name: str
    label: str
    kind: str = "text"
    required: bool = True
    options: object = None
    default: object = ""

@dataclass(frozen=True)
class Registry:
    label: str
    singular: str
    table: str
    tenant: str
    title: str
    icon: str
    fields: tuple
    columns: tuple
    description: str
    additional_fields: tuple = ()

STATUS = {"Ativo": "Ativo", "Inativo": "Inativo"}
YES_NO = {"N": "Não", "S": "Sim"}
STATES = {state: state for state in "AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO".split()}
PAYMENTS = {1: "Dinheiro", 2: "Cartão", 3: "Isento", 4: "Parceiro"}
MOVEMENT_STATES = ("Aberto", "Liberado", "Fechado", "Cancelado")

def status(name):
    return Field(name, "Situação", "choice", options=STATUS, default="Ativo")

def reference(name, label, registry, required=True):
    return Field(name, label, "reference", required, registry)

def person(label, singular, table, prefix, icon):
    fields = (
        Field(prefix+"_Nome", "Nome completo"),
        Field(prefix+"_CPF", "CPF", "cpf", False),
        Field(prefix+"_RG", "RG", required=False),
        Field(prefix+"_CNH", "CNH", required=False),
        Field(prefix+"_Cep", "CEP", "cep", False),
        Field(prefix+"_Endereco", "Endereço", required=False),
        Field(prefix+"_Complemento", "Complemento", required=False),
        Field(prefix+"_Bairro", "Bairro", required=False),
        Field(prefix+"_Cidade", "Cidade", required=False),
        Field(prefix+"_UF", "UF", "choice", False, STATES),
        status(prefix+"_Situacao"),
    )
    if prefix != "PRO":
        fields += (Field(prefix+"_Apelido", "Apelido", required=False),)
    secondary_column = prefix + ("_Apelido" if prefix in {"MOT", "COB"} else "_Cidade")
    return Registry(label, singular, table, prefix+"_Empresa", prefix+"_Nome", icon,
                    fields, (prefix+"_Nome", secondary_column, prefix+"_Situacao"),
                    f"Gerencie o cadastro de {label.lower()} da empresa.")

def description(label, singular, table, prefix, icon, extra=()):
    title = prefix+"_DESCRICAO"
    situation = prefix+"_SITUACAO"
    return Registry(label, singular, table, prefix+"_EMPRESA", title, icon,
                    (Field(title, "Descrição"), *extra, status(situation)),
                    (title, *(field.name for field in extra), situation),
                    f"Gerencie o cadastro de {label.lower()} da empresa.")

REGISTRIES = {
    "empresas": Registry("Empresas", "Empresa", "csb01000", "id",
                         "B01_Nome_Fantasia", "building", (
        Field("B01_Nome_Fantasia", "Nome fantasia"), Field("B01_Razao_Social", "Razão social"),
        Field("B01_CGC", "CNPJ", "cnpj", False), Field("B01_Telefone", "Telefone", required=False),
        Field("B01_E_mail", "E-mail", "email", False), Field("B01_Endereco", "Endereço", required=False),
        Field("B01_Numero_End", "Número", "integer32", False), Field("B01_Bairro", "Bairro", required=False),
        Field("B01_Cidade", "Cidade"), Field("B01_UF", "UF", "choice", options=STATES, default="PA"),
        Field("B01_CEP", "CEP", "cep", False),
    ), ("B01_Nome_Fantasia", "B01_Razao_Social", "B01_Cidade", "B01_UF"), "Gerencie as empresas cadastradas no sistema.",
    additional_fields=(
        Field("B01_Insc_Estadual", "Inscrição estadual", "registration", False),
        Field("B01_InscMunicipal", "Inscrição municipal", "registration", False),
        Field("B01_Insc_Junta", "Inscrição na Junta Comercial", "registration", False),
        Field("B01_Data_Inscricao", "Data de inscrição", "date", False),
        Field("B01_CNAE_Fiscal", "CNAE fiscal", "integer32", False),
        Field("B01_SUFRAMA_Emp", "SUFRAMA", required=False),
        Field("B01_Ramo_Empresa", "Ramo de atividade", required=False),
        Field("B01_Optante", "Código de opção tributária", "int", False),
        Field("B01_Codg_Cidade", "Código da cidade", "integer32", False),
        Field("B01_NumResidencia", "Número da residência", "int", False),
        Field("B01_Fax", "Fax", required=False),
        Field("B01_Home_Page", "Site", required=False),
        Field("B01_Slogam_Empresa_1", "Slogan da empresa (linha 1)", required=False),
        Field("B01_Slogam_Empresa_2", "Slogan da empresa (linha 2)", required=False),
        Field("B01_GrupoEmpresa", "Grupo empresarial", "int", False),
        Field("B01_Cod_Cliente_Aux", "Código auxiliar do cliente", "integer32", False),
        Field("B01_Almox_Padrao", "Almoxarifado padrão", "int", False),
        Field("B01_Almox_Transfer", "Almoxarifado de transferência", "int", False),
        Field("B01_WMS", "Usa WMS", "choice", False, YES_NO),
        Field("B01_BD_Distribuida", "Banco de dados distribuído", "choice", False, YES_NO),
        Field("B01_Diretorio_Instal", "Diretório de instalação", required=False),
        Field("B01_Data_Ult_Copia", "Data da última cópia", "date", False),
        Field("B01_Data_ult_Restaur", "Data da última restauração", "date", False),
    )),
    "parametros": Registry("Parâmetros", "Parâmetro", "csa01000", "A01_Filial",
                           "A01_Descricao", "settings", (
        Field("A01_Tipo", "Tipo", "choice", options={"1": "1", "2": "2"}, default="1"),
        Field("A01_Descricao", "Descrição"), Field("A01_Conteudo", "Conteúdo", required=False),
    ), ("A01_Descricao", "A01_Tipo", "A01_Conteudo"), "Configure as regras operacionais da empresa selecionada."),
    "rotas": Registry("Rotas", "Rota", "ROTA", "ROT_Empresa", "ROT_Descricao", "route", (
        Field("ROT_Descricao", "Destino / descrição"), Field("ROT_Valor", "Valor da passagem", "money"),
        Field("ROT_Promocao", "Promoção", "choice", options=YES_NO, default="N"), status("ROT_Situacao"),
    ), ("ROT_Descricao", "ROT_Valor", "ROT_Promocao", "ROT_Situacao"), "Cadastre os destinos e as tarifas da empresa."),
    "motoristas": person("Motoristas", "Motorista", "MOTORISTA", "MOT", "users"),
    "cobradores": person("Cobradores", "Cobrador", "COBRADOR", "COB", "users"),
    "proprietarios": person("Proprietários", "Proprietário", "PROPRIETARIO", "PRO", "users"),
    "autorizacoes": Registry("Autorizações", "Autorização", "AUTORIZACAO", "AUT_Empresa",
                              "AUT_PlacaCarro", "shield", (
        Field("AUT_Numero", "Número da autorização", required=False),
        Field("AUT_PlacaCarro", "Placa do veículo"), Field("AUT_QtdeVagas", "Vagas do veículo", "positive"),
        reference("AUT_CodgProprietario", "Proprietário", "proprietarios"),
        reference("AUT_CodgMotorista", "Motorista", "motoristas"),
        reference("AUT_CodgCobrador", "Cobrador", "cobradores", False), status("AUT_Situacao"),
    ), ("AUT_Numero", "AUT_PlacaCarro", "AUT_CodgProprietario", "AUT_QtdeVagas", "AUT_Situacao"),
        "Vincule veículos, capacidade e equipes às autorizações."),
    "categorias": description("Categorias", "Categoria", "CATEGORIA", "CAT", "layers"),
    "contas": description("Contas", "Conta", "CONTA", "CON", "wallet",
                          (Field("CON_SALDO", "Saldo inicial", "balance", default=0),)),
    "caixa": Registry("Caixa", "Lançamento", "MCAIXA", "MCA_EMPRESA", "MCA_DESCRICAO", "wallet", (
        Field("MCA_TIPO_MOVTO", "Tipo de movimento", "choice", options={"E": "Entrada", "S": "Saída", "T": "Transferência"}, default="E"),
        Field("MCA_DATA_MOVTO", "Data do movimento", "date"),
        reference("MCA_CODG_CONTA", "Conta", "contas"),
        reference("MCA_CODG_CONTA_DEST", "Conta de destino (transferência)", "contas", False),
        reference("MCA_CATEGORIA", "Categoria", "categorias"),
        Field("MCA_DESCRICAO", "Descrição"),
        Field("MCA_VALOR", "Valor", "money"), status("MCA_SITUACAO"),
    ), ("MCA_DATA_MOVTO", "MCA_DESCRICAO", "MCA_CODG_CONTA", "MCA_TIPO_MOVTO", "MCA_VALOR", "MCA_SITUACAO"),
        "Consulte e registre as movimentações financeiras da empresa."),
    "motivos": description("Motivos", "Motivo", "MOTIVO", "MTV", "note"),
    "suspensoes": Registry("Suspensões", "Suspensão", "SUSPENSAO", "SUS_Empresa",
                           "SUS_Observacao", "pause", (
        Field("SUS_TipoPessoa", "Tipo de vínculo", "choice", options={1: "Motorista", 2: "Cobrador", 3: "Proprietário", 4: "Autorização"}, default=1),
        reference("SUS_CodgMotorista", "Motorista", "motoristas", False),
        reference("SUS_CodgCobrador", "Cobrador", "cobradores", False),
        reference("SUS_CodgProprietario", "Proprietário", "proprietarios", False),
        reference("SUS_CodgAutorizacao", "Autorização", "autorizacoes", False),
        reference("SUS_CodgMotSupensao", "Motivo", "motivos"),
        Field("SUS_Data", "Início", "date"), Field("SUS_QtdeDias", "Duração em dias", "positive", default=1),
        Field("SUS_Observacao", "Observação", "textarea", False), status("SUS_Situacao"),
    ), ("SUS_TipoPessoa", "SUS_CodgMotSupensao", "SUS_Data", "SUS_DataFimSupensao", "SUS_QtdeDias", "SUS_Situacao"),
        "Registre suspensões de Pessoas e autorizações."),
}

ADMIN_ONLY = {"empresas", "parametros"}
NAV_GROUPS = (
    ("CADASTROS", ("rotas", "motoristas", "cobradores", "autorizacoes", "proprietarios", "motivos", "suspensoes")),
    ("FINANCEIRO", ("categorias", "contas", "caixa")),
    ("ADMINISTRAÇÃO", ("empresas", "parametros")),
)

PARAMETERS = {
    "P001_NOPASSAGEM": ("184410", "Último número de passagem emitido"),
    "P002_VLRTXCARTAO": ("0,50", "Taxa para pagamento em cartão"),
    "P003_QTDEMINVIAGEM": ("15", "Referência de vagas por viagem"),
    "P004_VLRTXASSOCIACAO": ("20", "Taxa padrão da associação"),
    "P005_IMPPASSAGEM": ("N", "Exibir comprovante após a emissão"),
    "P006_CAT_PADRAO": ("1", "Categoria padrão para lançamento no caixa"),
    "P008_DECRETOELEICAO": ("N", "Exibir mensagem de decreto no comprovante"),
    "P009_MENS_DECRETO": ("", "Mensagem de decreto para impressão"),
    "P010_VALPASSPROM": ("10", "Valor da passagem promocional"),
    "P011_IMPVOLTAPROM": ("N", "Indicação de volta em passagem promocional"),
    "P012_ALT_TAXA_ASSOC": ("N", "Parâmetro legado de alteração da taxa da associação"),
    "P013_VLRTXPARCEIRO": ("3", "Taxa para pagamento de parceiro"),
    "P014_DESCVLRTXASSOC": ("10", "Taxa adicional padrão nesta demonstração"),
    "P015_ALT_TAXA_ADIC": ("N", "Parâmetro legado de alteração da taxa adicional"),
}
