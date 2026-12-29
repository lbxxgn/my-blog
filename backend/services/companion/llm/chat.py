"""个人成长伴侣的提示词与模型调用。 - chat"""


from backend.services.companion.llm.prompts import COMPANION_SYSTEM_PROMPT
from backend.services.companion.llm.common import resolve_provider


def generate_post_response(post, memories, history, message='', mode='understand', provider=None,
                           profile='', compact=False):
    provider = provider or resolve_provider(post['author_id'])
    mode_instructions = {
        'understand': '先准确接住这个人的处境与感受，让对方感到被理解，不急着给建议。',
        'clarify': '温和地帮助区分事实、感受、担心和真正需要面对的问题，把混乱理清，但不替对方下结论。',
        'perspective': '在理解原文的基础上提供一个不同角度或可能被忽略的因素，不为了反对而反对。',
        'decision': '陪对方看清这个选择背后的核心冲突、价值观取舍和未知信息，不替对方决定；可指出一个小成本验证方向。',
    }
    profile_text = profile or '（还没有完整的自我画像）'
    memory_text = '\n'.join(
        f"- [{'已确认' if item['status'] == 'confirmed' else '待确认推测'}] {item['content']}"
        for item in memories
    ) or '（暂无已形成的理解）'
    history_text = '\n'.join(
        f"{'作者' if item['role'] == 'user' else '伴侣'}：{item['content']}"
        for item in history[-12:]
    ) or '（这是本次对话的开始）'
    current_message = message or '请先读这篇记录，告诉我你具体理解了什么，再问我一个值得继续想的问题。'
    length_guide = '控制在 220 字以内，像朋友聊天一样简洁自然。' if compact else '控制在 600 字以内。'
    prompt = f"""你对这个人形成的整体理解（只是现阶段的理解，不是定义）：
<self_portrait>
{profile_text}
</self_portrait>

伴侣目前掌握的具体线索。待确认内容只能作为假设，不能当成事实：
<memory>
{memory_text}
</memory>

当前日常记录：
<journal>
标题：{post['title'] or '未命名记录'}
日期：{post['created_at']}
正文：{post['text'][:8000]}
</journal>

本次对话历史：
<conversation>
{history_text}
</conversation>

作者这次说：
<message>
{current_message}
</message>

本次交流方式：{mode_instructions.get(mode, mode_instructions['understand'])}

请直接回应对方。{length_guide}可以自然引用当前记录中的具体原话，但不要伪造其他经历或引用。
"""
    result = provider.generate_text(
        prompt,
        system_prompt=COMPANION_SYSTEM_PROMPT,
        temperature=0.65,
        max_tokens=1200,
    )
    answer = (result.get('text') or '').strip()
    if not answer:
        raise ValueError('AI 返回了空回应')
    return answer, result


def generate_general_response(user_id, memories, history, message, related_records,
                              mode='understand', provider=None, profile='',
                              decision_context='', compact=False):
    provider = provider or resolve_provider(user_id)
    mode_instructions = {
        'chat': '像熟悉的朋友一样自然聊天：对方想倾诉时先理解接住，对方提问、讨论或征求意见时直接给出具体回应、看法或建议，不绕弯子，不强行共情，也不刻意反问。',
        'understand': '先准确理解对方的处境与感受，接住情绪，不急着给建议。',
        'clarify': '帮助区分事实、感受、猜测和真正需要思考的问题。',
        'perspective': '提供一个有依据的不同角度，指出可能被忽略的因素或内在矛盾。',
        'decision': '进入决策陪伴：先弄清真正要选什么，再用对方自己的价值观看选项，指出担心与事实的区别，最后只给一个最小成本的验证方向或关键问题。不要替对方做选择，不要直接甩优缺点清单。',
    }
    profile_text = profile or '（还没有形成完整的自我画像）'
    decision_text = decision_context or '（暂无历史决策结果可供参考）'
    memory_text = '\n'.join(
        f"- [{'已确认' if item['status'] == 'confirmed' else '待确认推测'}] {item['content']}"
        for item in memories
    ) or '（暂无已形成的理解）'
    history_text = '\n'.join(
        f"{'作者' if item['role'] == 'user' else '伴侣'}：{item['content']}"
        for item in history[-12:]
    ) or '（这是本次对话的开始）'
    records_text = '\n\n'.join(
        f"记录 ID {item['id']}｜{item['title'] or '未命名记录'}｜{item['created_at']}\n"
        f"{item['text'][:1200]}"
        for item in related_records
    ) or '（本次没有检索到相关历史记录）'
    length_guide = (
        '控制在 220 字以内，像熟悉的朋友一样说重点。'
        if compact else '控制在 650 字以内，像自然聊天，不要用机械的报告结构。'
    )
    prompt = f"""你对这个人的整体画像（现阶段理解，不是永久标签）：
<self_portrait>
{profile_text}
</self_portrait>

伴侣掌握的具体线索（待确认内容只能作为假设）：
<memory>
{memory_text}
</memory>

对方过去的选择与实际结果（用来理解对方，不是评判成败）：
<decision_history>
{decision_text}
</decision_history>

根据对方这次的话自动找到的历史日常记录：
<related_records>
{records_text}
</related_records>

连续对话历史：
<conversation>
{history_text}
</conversation>

作者这次的问题：
<message>
{message}
</message>

交流方式：{mode_instructions.get(mode, mode_instructions['understand'])}

请直接回应对方。{length_guide}只有 related_records 中实际提供的内容才能作为历史记录依据。
如果需要引用过去但相关记录不足，直接坦诚说“我现在的记录里还没找到足够依据”，不要补全过去；仍可以基于对方刚刚说的话交流。
"""
    result = provider.generate_text(
        prompt,
        system_prompt=COMPANION_SYSTEM_PROMPT,
        temperature=0.65,
        max_tokens=1400,
    )
    answer = (result.get('text') or '').strip()
    if not answer:
        raise ValueError('AI 返回了空回应')
    return answer, result
