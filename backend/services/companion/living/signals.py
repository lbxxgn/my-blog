"""伴侣“活着的理解地图”服务层：议程与语言、盲评隔离上下文、误读自检、里程碑与低频主动回看。 - signals"""

import logging
import re
from backend.models import (
    list_companion_user_assertions,
    list_companion_observations,
    list_active_rules_for_prompt,
    list_companion_misreads,
)
from backend.services.companion.understanding import _terms
from backend.services.companion.understanding import _lexical_score

logger = logging.getLogger(__name__)


MAX_ACTIVE_THREADS = 3


TENSION_DIMENSIONS = [
    ('autonomy',
     re.compile(r'自主|自由|安排|掌控|被迫|领导|管着|被催|听话|服从|规矩|干预|说了算'),
     ['想自己决定做事节奏', '被别人安排或催着走时的反应']),
    ('evaluation',
     re.compile(r'眼光|评价|认可|证明|丢人|丢脸|比较|落后|羡慕|优秀|期待我|怎么看我|面子|学历'),
     ['怕别人怎么看、在意评价', '想证明自己、不甘落后']),
    ('security',
     re.compile(r'稳定|收入|钱|风险|退路|保障|存款|安全感|失业|房贷|编制'),
     ['担心失去保障或没有退路', '稳定与安全感对自己意味着什么']),
    ('energy',
     re.compile(r'累|疲惫|耗竭|睡眠|失眠|休息|精力|撑不住|没力气|透支|熬夜'),
     ['精力耗尽时的反应与恢复', '身体紧绷、疲劳发出的信号']),
    ('uncertainty',
     re.compile(r'模糊|不确定|未知|怕错|万一|犹豫|没底|飘忽|说不清|悬着'),
     ['面对不确定时怕选错', '目标模糊时如何开始行动']),
    ('closeness',
     re.compile(r'关系|朋友|伴侣|父母|我妈|我爸|对象|亲密|吵架|冷战|拒绝|边界|愧疚|不好意思'),
     ['在关系里委屈自己或不敢拒绝', '别人的情绪和期待带来的压力']),
    ('meaning',
     re.compile(r'意义|热爱|糊弄|敷衍|投入|作品|价值感|没意思|空虚|真心喜欢|想做'),
     ['不想糊弄、想把事情做扎实', '真正投入和眼里有光的事情']),
    ('delivery',
     re.compile(r'完美|打磨|交付|拖延|开始不了|截止|发布|改来改去|抠细节|不敢发'),
     ['反复打磨、迟迟不想交出去', '先完成一版就行动的时刻']),
]


AGENDA_LABELS = {
    'vent': '想被接住（情绪倾诉，先听与接住感受，不立刻建议）',
    'understand': '想理清（理解处境、感受与原因，不急着给方案）',
    'challenge': '想被挑战（明确要不同意见，直接指出薄弱假设）',
    'decide': '要做选择（看清取舍与未知，给最小验证方向）',
    'change': '想改变（想试一个具体可逆的新走法）',
    'solve': '想解决（要实际答案、方法或完成具体任务，先直接给可用结果）',
    'open': '议程未明（按当句语气自然回应，优先接住再判断要不要推进）',
}


EXPLICIT_VENT_RE = re.compile(
    r'别.{0,8}(?:给)?建议|先别.{0,6}(?:分析|建议|讲道理|劝|给方案)|别安慰|不用安慰|只想.{0,8}说说|'
    r'陪我吐槽|听我说就行|不用帮我分析|先听我说')


EXPLICIT_CHALLENGE_RE = re.compile(
    r'骂醒我|直接说(?:问题|实话|重点)|别绕弯|泼点冷水|泼冷水|挑战我|别哄我|说真话')


VENT_EMOTION_RE = re.compile(
    r'烦死|崩溃|好难受|难受死了|委屈|心累|不想干了|撑不住|想哭|好绝望|提不起劲|一肚子火|窝火|烦躁得不行')


DECIDE_RE = re.compile(r'要不要|该不该|选哪个|选哪条|去不去|辞不辞|还是.{1,12}[？?]?$')


CLARIFY_RE = re.compile(r'为什么|到底|搞不懂|分不清|是不是我|怎么回事')


CHANGE_RE = re.compile(r'想改|想试试|怎么调整|怎么走出来|不想再这样|想做点改变')


SOLVE_RE = re.compile(
    r'怎么(?:用|写|装|安装|部署|配置|排查|解决|处理|做|查看|查|看)|如何|'
    r'帮我(?:写|改|排查|解决|翻译|总结|分析|整理|制定|推荐|看)|'
    r'请(?:写|改|翻译|总结|解释|推荐)|求(?:步骤|教程|方案)|报错|步骤|教程')


VIVID_WORDS = (
    '发紧', '发沉', '心口', '堵得慌', '憋屈', '憋着', '松下来', '松一口气', '糊弄', '踏实',
    '悬着', '耗着', '顶着', '扛住', '喘口气', '底气', '拧巴', '打结', '空落落', '托底',
    '兜底', '有劲', '没劲', '烦透', '不甘心', '不服气', '放不下', '舍不得', '不想敷衍',
)


def expand_cross_concept_queries(message, prior_context=''):
    """把表面话题映射到底层权衡维度，补充跨领域检索短语，避免只在同一话题词里打转。"""
    text = f'{prior_context or ""}\n{message or ""}'
    extra = []
    for _key, pattern, phrases in TENSION_DIMENSIONS:
        if pattern.search(text):
            for phrase in phrases:
                if phrase not in extra and not all(token in text for token in _terms(phrase) if len(token) >= 2):
                    extra.append(phrase)
    return extra[:5]


def detect_agenda(message):
    text = (message or '').strip()
    if not text:
        return 'open', AGENDA_LABELS['open']
    if EXPLICIT_VENT_RE.search(text):
        return 'vent', f'{AGENDA_LABELS["vent"]}（当句有明确“先别建议/先听我说”指令，最高优先）'
    if EXPLICIT_CHALLENGE_RE.search(text):
        return 'challenge', f'{AGENDA_LABELS["challenge"]}（当句明确要求直接说真话，最高优先）'
    if CHANGE_RE.search(text):
        return 'change', AGENDA_LABELS['change']
    if DECIDE_RE.search(text):
        return 'decide', AGENDA_LABELS['decide']
    if VENT_EMOTION_RE.search(text) and not text.endswith(('?', '？')):
        return 'vent', AGENDA_LABELS['vent']
    if SOLVE_RE.search(text):
        return 'solve', AGENDA_LABELS['solve']
    if CLARIFY_RE.search(text):
        return 'understand', AGENDA_LABELS['understand']
    return 'open', AGENDA_LABELS['open']


def extract_user_own_words(user_id, message, settings, limit=8):
    words = []
    for match in re.findall(r'[「“]([^」”\n]{2,14})[」”]', message or ''):
        cleaned = match.strip()
        if cleaned and cleaned not in words:
            words.append(cleaned)

    pool = []
    for item in list_companion_user_assertions(user_id, active_only=True, limit=30):
        if item.get('content'):
            pool.append(item['content'])
    for item in list_companion_observations(user_id, settings=settings, limit=120)[:60]:
        if item.get('quote'):
            pool.append(item['quote'])
    pool.append(message or '')
    joined = '\n'.join(pool)
    for marker in VIVID_WORDS:
        if marker not in joined:
            continue
        for line in pool:
            idx = line.find(marker)
            if idx < 0:
                continue
            start = max(0, idx - 4)
            end = min(len(line), idx + len(marker) + 4)
            fragment = line[start:end].strip('，。、；：\n ')
            if len(fragment) >= len(marker) and fragment not in words:
                words.append(fragment)
                break
    return words[:limit]


def build_misread_self_check_text(user_id, message, limit=4):
    misreads = list_companion_misreads(user_id, active_only=True, limit=40)
    if not misreads:
        return '（暂无已记录的误读）'

    def score(item):
        overlap = _lexical_score(_terms(message), item['mistaken_frame'] + ' ' + item.get('condition', ''))
        return overlap + min(item.get('occurrences', 1), 5) * 0.05

    ranked = sorted(misreads, key=lambda item: (score(item), item['occurrences'], item['id']), reverse=True)
    lines = []
    for item in ranked[:limit]:
        line = (
            f"- 我过去容易误读成：“{item['mistaken_frame']}”"
            f"｜你纠正的事实是：“{item['user_correction_quote'] or item['corrected_frame']}”"
            f"｜正确的理解：{item['corrected_frame']}（类似误读发生过 {item['occurrences']} 次）"
        )
        if item.get('condition'):
            line += f"｜触发场景：{item['condition']}"
        lines.append(line)
    return '\n'.join(lines)


def build_interaction_rules_text(user_id):
    rules = list_active_rules_for_prompt(user_id, limit=12)
    if not rules:
        return '（暂无用户确认的相处规则；此时当句明确指令优先于下拉交流方式）'
    lines = []
    for item in rules:
        line = f"- 规则：{item['rule']}"
        if item['condition']:
            line += f"（适用情形：{item['condition']}）"
        lines.append(line)
    return '\n'.join(lines)
