"""Documentos contratuais versionados e prova de aceite.

Minuta de partida: sua publicação comercial exige revisão e identificação
real do fornecedor. O snapshot do texto disponibilizado e aceito é preservado
no log de auditoria, junto com a versão, o autor e a data do servidor.
"""
import hashlib
import json

from fastapi import HTTPException

from app.audit import record_event
from app.config import get_settings

REVISION = "2026-12-29"


def legal_document(settings=None):
    settings = settings or get_settings()
    provider = {
        "legal_name": settings.legal_provider_name or "Fornecedor ainda não identificado (minuta)",
        "cnpj": settings.legal_provider_cnpj or "A configurar antes da publicação",
        "address": settings.legal_provider_address or "A configurar antes da publicação",
        "support_email": settings.legal_support_email or "A configurar antes da publicação",
        "privacy_email": settings.legal_privacy_email or "A configurar antes da publicação",
    }
    approved = settings.legal_terms_approved
    content = {
        "revision": REVISION,
        "title": "Termos de Uso e Aviso de Privacidade — Concilia IA",
        "draft": not approved,
        "provider": provider,
        "terms": [
            {"title": "1. Fornecedor, contratação e documentos",
             "body": "A Concilia IA é fornecida pela pessoa jurídica identificada acima. Este documento regula o uso da plataforma, da interface e da API por empresas, escritórios contábeis e seus usuários autorizados. Ao criar uma conta, o usuário declara ter capacidade e autorização para representar a organização, quando aplicável. Leia e conserve uma cópia antes de aceitar. Contratos específicos e condições do plano apresentados na contratação complementam estes termos, sem reduzir direitos legais indisponíveis."},
            {"title": "2. Finalidade e limites do serviço",
             "body": "A plataforma oferece recursos de organização de documentos, conciliação financeira, bancária e fiscal, relatórios, automação e apoio por inteligência artificial. É ferramenta de apoio, não instituição financeira, não mantém custódia de recursos e não substitui contador, auditor, advogado, consultor tributário ou decisão humana. Resultados, classificações e apurações precisam ser conferidos com os documentos originais e as fontes oficiais antes de qualquer decisão, pagamento, obrigação fiscal ou declaração. O playground usa apenas exemplos simulados e não deve receber segredos ou dados reais."},
            {"title": "3. Cadastro, acesso e responsabilidades do cliente",
             "body": "Forneça informações verdadeiras e atualizadas. Mantenha suas credenciais em sigilo, conceda acesso somente a pessoas autorizadas, revise permissões e comunique suspeitas de uso indevido. A organização responde pelas instruções de tratamento e pelos arquivos e acessos que disponibiliza, inclusive quando atua por conta de clientes, devendo ter autorização e base legal adequadas. Não compartilhe senhas bancárias ou chaves fora dos mecanismos próprios da plataforma."},
            {"title": "4. Uso permitido e segurança",
             "body": "É permitido usar o serviço conforme a finalidade contratada e os limites do plano. É vedado fraudar, violar direitos de terceiros, transmitir malware, acessar organizações sem autorização, explorar vulnerabilidades, contornar limites ou usar a API para finalidade ilícita. Testes de segurança em produção requerem autorização expressa. A Concilia IA poderá adotar medidas proporcionais para prevenir abuso ou risco, com comunicação quando possível e respeito ao direito de defesa e às obrigações legais."},
            {"title": "5. Inteligência artificial, integrações e revisão",
             "body": "Extrações automáticas, modelos de IA e regras podem interpretar dados incorretamente ou produzir resultados incompletos. O cliente deve validar sugestões antes da confirmação. Integrações dependem de autorização, disponibilidade, regras e qualidade dos terceiros; o cliente pode desativá-las. Funcionalidades de IA que usem serviços externos devem ser habilitadas conforme as condições contratadas e informações de tratamento aplicáveis. A Concilia IA continua responsável pelas obrigações que lhe cabem."},
            {"title": "6. Planos, preços e pagamentos",
             "body": "O preço, a periodicidade, os limites, as funcionalidades e as condições de teste e renovação serão exibidos antes de uma contratação onerosa. O cadastro de teste não autoriza cobrança fora das condições expressamente contratadas. A cobrança, quando contratada, poderá ser processada por prestadores de pagamento. Alterações comerciais serão informadas com antecedência adequada e não afetam direitos já adquiridos. Consulte as condições do plano e o canal de suporte para dúvidas, troca ou cancelamento."},
            {"title": "7. Cancelamento, arrependimento e exportação",
             "body": "A organização pode solicitar cancelamento pelos meios disponibilizados no sistema ou pelo suporte. Efeitos da rescisão, eventual cobrança já devida e restituição seguem a contratação e a legislação aplicável. Em relações de consumo nas quais incida o direito de arrependimento de contratação à distância, são preservados o prazo legal de sete dias e a restituição devida. Antes do encerramento, exporte os dados que precisar conservar. Solicitações posteriores de acesso, portabilidade ou eliminação serão avaliadas conforme a lei, as obrigações de guarda e os meios disponíveis."},
            {"title": "8. Disponibilidade e alterações",
             "body": "A Concilia IA busca manter a operação segura e disponível, mas atualizações, manutenção, falhas de infraestrutura e interrupções de terceiros podem causar indisponibilidade. Não se presume SLA específico sem acordo. Incidentes serão tratados conforme as obrigações aplicáveis. Alterações relevantes destes termos serão comunicadas e submetidas à aceitação quando necessário, sem aplicar retroativamente mudanças contratuais desfavoráveis."},
            {"title": "9. Propriedade intelectual e conteúdo",
             "body": "O software, marca e documentação pertencem aos respectivos titulares. O cliente recebe licença limitada ao uso contratado. O cliente e seus titulares conservam os direitos sobre seus dados e documentos; o tratamento pelo fornecedor é limitado aos propósitos autorizados e obrigações aplicáveis. Não há transferência de titularidade dos dados pelo simples upload."},
            {"title": "10. Responsabilidades e direitos preservados",
             "body": "Cada parte responde por seus atos, obrigações e danos na medida da legislação aplicável. A necessidade de conferência humana não exclui a responsabilidade do fornecedor por defeitos do serviço, falhas imputáveis, descumprimento contratual ou legal, nem limita direitos indisponíveis. Não há garantia de resultado financeiro, fiscal ou contábil específico. Eventuais limitações ou repartições de responsabilidade em contrato empresarial devem ser válidas, proporcionais e expressamente negociadas conforme o caso."},
            {"title": "11. Suspensão, encerramento e solução de conflitos",
             "body": "Suspensões e encerramentos observarão motivos legítimos, proporcionalidade, condições contratuais e a legislação. Em caso de divergência, procure primeiramente o suporte, sem prejuízo de reclamações a autoridades competentes e do acesso à Justiça. Aplica-se a legislação brasileira; a competência será determinada pelas regras legais, preservado o foro do consumidor quando aplicável."},
            {"title": "12. Registro eletrônico de aceite",
             "body": "O aceite é uma manifestação afirmativa, não pré-selecionada. Para comprovação e segurança serão registrados a versão e o conteúdo disponibilizado, a identificação da conta, o horário do servidor e dados técnicos da sessão. O aceite não constitui consentimento genérico para toda finalidade de tratamento de dados, nem renúncia a direitos. Guarde sua cópia e contate o suporte se identificar divergências."},
        ],
        "privacy": [
            {"title": "1. Quem trata os dados",
             "body": "A pessoa jurídica identificada acima atua como controladora dos dados necessários ao cadastro, contratação, segurança, suporte e cumprimento de suas obrigações. Em relação aos dados de clientes e terceiros importados para conciliação, os papéis de controlador e operador dependem das decisões e instruções efetivas; em regra, a organização define a finalidade e a Concilia IA atua sob suas instruções. O escritório deve informar e orientar seus próprios clientes conforme suas responsabilidades."},
            {"title": "2. Categorias, finalidades e bases legais",
             "body": "Podem ser tratados dados cadastrais e profissionais (nome, e-mail, organização e CNPJ), dados de acesso (identificação, registros de sessão, IP e navegador), comunicações de suporte, assinaturas e identificadores de pagamento, e dados presentes nos documentos autorizados (transações, contas, contrapartes e dados fiscais). Usamos esses dados para prestar o serviço, administrar contas e planos, manter segurança e registros, atender solicitações, cumprir obrigações e exercer direitos. As bases podem incluir execução de contrato, obrigação legal, exercício regular de direitos e legítimo interesse quando cabível e avaliado; quando consentimento específico for exigido, deverá ser obtido separadamente e poderá ser revogado nos termos da LGPD."},
            {"title": "3. Documentos financeiros e minimização",
             "body": "Envie apenas informações necessárias à conciliação e abrangidas pelas suas autorizações. Dados financeiros podem demandar cuidados especiais; evite incluir dados excessivos ou sensíveis sem necessidade e base legal apropriada. Os dados de terceiros não são automaticamente autorizados pelo aceite do titular da conta."},
            {"title": "4. Compartilhamento e transferências",
             "body": "Prestadores de infraestrutura, armazenamento, e-mail, cobrança e integrações podem tratar dados estritamente necessários à função contratada. Serviços externos de IA podem receber dados necessários quando a funcionalidade for habilitada. O fornecedor deve informar os prestadores aplicáveis, as condições e, se houver transferência internacional, seu mecanismo de conformidade, antes da operação comercial. Compartilhamentos com autoridades serão limitados às hipóteses legalmente autorizadas ou obrigatórias."},
            {"title": "5. Conservação e encerramento",
             "body": "Os dados serão conservados pelo tempo necessário às finalidades, ao vínculo contratual e às obrigações legais, regulatórias ou de exercício de direitos aplicáveis. Registros de aceite e acesso podem precisar ser retidos para segurança e comprovação. Após o encerramento, pedidos de eliminação serão tratados de acordo com a LGPD e as hipóteses legais de conservação, inclusive em cópias de segurança com ciclo de expiração definido. O cronograma efetivo de retenção e os canais de atendimento devem estar documentados e operacionalizados antes da oferta comercial."},
            {"title": "6. Segurança e incidentes",
             "body": "São adotadas medidas técnicas e administrativas proporcionais aos riscos, incluindo mecanismos de autenticação, controle de acesso e isolamento entre organizações. Nenhum sistema elimina todo risco. Incidentes serão avaliados e tratados; quando exigido, o controlador realizará as comunicações previstas em lei e na regulamentação da ANPD. Caso perceba incidente ou perda de credencial, use o canal de suporte e de privacidade."},
            {"title": "7. Direitos do titular e atendimento",
             "body": "Nos termos da LGPD, o titular pode solicitar confirmação e acesso, correção, informações sobre compartilhamento, anonimização, bloqueio ou eliminação de dados nas hipóteses legais, portabilidade conforme regulamentação, revisão de decisões automatizadas quando aplicável, e revogação de consentimento específico. Envie a solicitação pelo contato de privacidade informado, com comprovação de identidade proporcional. Quando a organização cliente for controladora, o fornecedor cooperará com ela para atendimento. É preservado o direito de peticionar à ANPD e buscar outros meios legais."},
            {"title": "8. Tecnologias de sessão e mudanças",
             "body": "A interface utiliza mecanismos de armazenamento do navegador para manter sessão e seleção de contexto, e registros técnicos para segurança e funcionamento. Tecnologias adicionais, se adotadas, devem ser informadas, com escolhas separadas quando necessário. Este aviso será atualizado quando as práticas mudarem; alterações relevantes serão comunicadas. A ciência deste aviso não equivale a autorização para publicidade ou tratamentos não necessários."},
        ],
    }
    encoded = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    return {**content, "version": f"{REVISION}.{digest}", "sha256": digest,
            "registration_available": approved or not settings.is_production}


def require_acceptance(accept_terms, terms_version):
    document = legal_document()
    if not document["registration_available"]:
        raise HTTPException(503, detail={"code": "legal_not_published", "message": "O cadastro comercial está indisponível até a publicação dos termos revisados."})
    if accept_terms is not True:
        raise HTTPException(422, detail={"code": "terms_required", "message": "Leia e aceite os Termos de Uso para continuar."})
    if terms_version != document["version"]:
        raise HTTPException(409, detail={"code": "terms_version_mismatch", "message": "A versão dos termos mudou. Leia a versão atual e confirme novamente."})
    return document


def record_acceptance(db, *, user_id, tenant_id, company_id=None, document, source):
    # O snapshot preserva inclusive a identidade do fornecedor e o conteúdo
    # exato apresentado; nunca armazena senha, token ou credenciais.
    record_event(db, action="legal.terms_accepted", actor_user_id=user_id, tenant_id=tenant_id,
                 company_id=company_id, entity_type="user", entity_id=user_id,
                 details={"version": document["version"], "sha256": document["sha256"],
                          "source": source, "document": document})
