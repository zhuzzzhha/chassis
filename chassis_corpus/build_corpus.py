import json, csv, pathlib, collections, re
P=pathlib.Path(__file__).parent

def A(id, typ, maneuver=None, speed=None, placement=None, trigger=None, role=None, state=None):
    a={'id':id,'type':typ}
    for k,v in [('role',role),('state',state),('maneuver',maneuver),('speed_mps',speed),('placement',placement),('trigger',trigger)]:
        if v is not None:a[k]=v
    return a

def L(anchor, relation, reference=None, side=None):
    d={'anchor':anchor,'relation':relation}
    if reference:d['reference_actor']=reference
    if side:d['side']=side
    return d

def T(kind, reference=None, val=None):
    d={'type':kind}
    if reference:d['reference_actor']=reference
    if val is not None:d['value']=val
    return d

def S(text, klass, actors, *, environment=None, comments=None, paraphrase=None, difficulty=None):
    d={'operation':'add','actors':actors,'assumptions':[], 'provenance':{}}
    if environment:d['environment']=environment
    # Provenance remains intentionally empty pending expert span-level annotation.
    return {'text':text,'scenario_class':klass,'draft_dsl':d,'paraphrase':paraphrase,'complexity':difficulty or ('complex' if len(actors)>=3 else 'medium' if len(actors)==2 or any('trigger' in a for a in actors) else 'simple'), 'notes':comments or ''}

rows=[
 S('Пешеход переходит ближайший к эго пешеходный переход, его скорость 5 м/с','pedestrian_crossing',[A('ped_1','pedestrian','cross_road',[5,5],L('crosswalk','nearest_on_ego_path'))],comments='Пользовательский пример; 5 м/с требует экспертной проверки физической допустимости.',paraphrase='Добавь пешехода со скоростью 5 метров в секунду на ближайшую зебру впереди эго.'),
 S('Пешеход начинает переходить дорогу по ближайшей к эго зебре','pedestrian_crossing',[A('ped_1','pedestrian','cross_road',placement=L('crosswalk','nearest_on_ego_path'))],paraphrase='На ближайшем переходе перед эго человек переходит улицу.'),
 S('Женщина идет через нерегулируемый пешеходный переход со скоростью 1,2 м/с','pedestrian_crossing',[A('ped_1','pedestrian','cross_road',[1.2,1.2],L('crosswalk','nearest_on_ego_path'))],environment={'crosswalk_control':'uncontrolled'}),
 S('Пешеход стоит у правого края ближайшей зебры и ожидает','pedestrian_crossing',[A('ped_1','pedestrian','wait',placement=L('crosswalk','at_edge',side='right'))]),
 S('Два пешехода переходят ближайший переход в противоположных направлениях','pedestrian_crossing',[A('ped_1','pedestrian','cross_road',placement=L('crosswalk','nearest_on_ego_path',side='left')),A('ped_2','pedestrian','cross_road',placement=L('crosswalk','nearest_on_ego_path',side='right'))],comments='Направления требуют точного определения относительной стороны, в DSL пока зафиксирована только сторона старта.'),
 S('Велосипедист пересекает пешеходный переход перед эго','pedestrian_crossing',[A('cyclist_1','cyclist','cross_road',placement=L('crosswalk','nearest_on_ego_path'))],comments='Нужно уточнить политику разрешённых акторов на переходе.'),
 S('Пешеход бежит через дорогу вне перехода справа налево','pedestrian_crossing',[A('ped_1','pedestrian','cross_road',placement=L('road','ahead_of_ego',side='right'))],comments='Направление перехода можно расширить полем crossing_direction.'),
 S('Пешеход выходит на проезжую часть из-за припаркованного фургона справа от эго','occlusion',[A('van_1','van',state='parked',role='occluder',placement=L('roadside','ahead_of_ego',side='right')),A('ped_1','pedestrian','cross_road',placement=L('actor','behind','van_1'))],paraphrase='Справа стоит фургон, за которым скрыт человек; человек выходит на дорогу.'),
 S('Ребёнок появляется из-за припаркованного автомобиля и выбегает перед эго','occlusion',[A('car_1','car',state='parked',role='occluder',placement=L('roadside','ahead_of_ego')),A('ped_1','pedestrian_child','cross_road',placement=L('actor','behind','car_1'))],comments='В DSL пока нет точного представления действия внезапного появления.'),
 S('Когда эго поравняется с автобусом на остановке, из-за автобуса выходит пешеход','occlusion',[A('bus_1','bus',state='stopped',role='occluder',placement=L('bus_stop','ahead_of_ego')),A('ped_1','pedestrian','cross_road',placement=L('actor','behind','bus_1'),trigger=T('ego_aligned_with_actor','bus_1'))],paraphrase='Пешеход должен выйти из-за стоящего автобуса в тот момент, когда эго окажется рядом с ним.'),
 S('За автобусом на остановке стоит второй пешеход, который ждёт, пока автобус отъедет','occlusion',[A('bus_1','bus','depart',placement=L('bus_stop','ahead_of_ego')),A('ped_1','pedestrian','wait',placement=L('actor','behind','bus_1'),trigger=T('after_actor_departure','bus_1'))],comments='Триггер после отправления требует уточнения: ждать до/начать двигаться после.'),
 S('Пешеход появляется из-за грузовика, когда TTC до эго составляет 2–3 секунды','occlusion',[A('truck_1','truck',state='parked',role='occluder',placement=L('roadside','ahead_of_ego')),A('ped_1','pedestrian','cross_road',placement=L('actor','behind','truck_1'),trigger=T('ttc_to_ego',val=[2,3]))],paraphrase='Создай выход пешехода из-за припаркованного грузовика при TTC 2–3 с.'),
 S('Машина перестраивается в полосу эго слева','lane_change',[A('car_1','car','lane_change',placement=L('ego_lane','merge_from_adjacent',side='left'))],paraphrase='Автомобиль слева должен встроиться непосредственно в полосу эго.'),
 S('Автомобиль справа подрезает эго на скорости 15 м/с','lane_change',[A('car_1','car','cut_in',[15,15],L('ego_lane','merge_from_adjacent',side='right'))]),
 S('Грузовик перестраивается слева перед эго','lane_change',[A('truck_1','truck','lane_change',placement=L('ego_lane','merge_from_adjacent',side='left'))]),
 S('Два автомобиля одновременно перестраиваются с соседних полос в полосу эго','lane_change',[A('car_1','car','lane_change',placement=L('ego_lane','merge_from_adjacent',side='left')),A('car_2','car','lane_change',placement=L('ego_lane','merge_from_adjacent',side='right'))],comments='Нужна явная общая временная привязка для одновременности.'),
 S('Впереди эго автомобиль перестраивается вправо, освобождая полосу','lane_change',[A('car_1','car','lane_change',placement=L('ego_lane','ahead_of_ego',side='right'))],comments='Placement задаёт исходное положение, destination_lane требует отдельного поля.'),
 S('Эго догоняет медленный автомобиль; тот перестраивается влево после сближения','lane_change',[A('car_1','car','lane_change',placement=L('ego_lane','ahead_of_ego'),trigger=T('ego_approaches_actor','car_1'))],comments='Триггер самоссылочный: необходима семантическая проверка и замена на ego; пример намеренно оставлен для ревью.'),
 S('Автомобиль перед эго резко тормозит','lead_braking',[A('car_1','car','brake',placement=L('ego_lane','ahead_of_ego'))],paraphrase='Лидер в полосе движения эго выполняет интенсивное торможение.'),
 S('Лидер начинает тормозить, когда расстояние до эго станет 20 м','lead_braking',[A('car_1','car','brake',placement=L('ego_lane','ahead_of_ego'),trigger=T('distance_to_ego_m',val=[20,20]))]),
 S('Машина впереди едет 10 м/с, затем резко тормозит','lead_braking',[A('car_1','car','brake',[10,10],L('ego_lane','ahead_of_ego'))],comments='Для двухфазного поведения требуется расширение DSL временными фазами.'),
 S('Перед эго едет автобус, который останавливается у остановки','lead_braking',[A('bus_1','bus','stop',placement=L('bus_stop','ahead_of_ego'))]),
 S('Грузовик в полосе эго начинает тормозить при TTC 3 секунды','lead_braking',[A('truck_1','truck','brake',placement=L('ego_lane','ahead_of_ego'),trigger=T('ttc_to_ego',val=[3,3]))],paraphrase='Грузовик перед эго должен затормозить при времени до сближения три секунды.'),
 S('Перед эго два автомобиля: первый резко тормозит, второй следует за ним','lead_braking',[A('car_1','car','brake',placement=L('ego_lane','ahead_of_ego')),A('car_2','car','follow',placement=L('actor','behind','car_1'))],comments='Неизвестен порядок относительно эго; требует экспертной аннотации.'),
 S('Автомобиль справа выезжает с второстепенной дороги на нерегулируемый перекрёсток','intersection',[A('car_1','car','enter_intersection',placement=L('intersection','from_right_approach'))],environment={'junction':'uncontrolled'},paraphrase='На перекрёстке без светофора справа появляется машина с примыкающей дороги.'),
 S('Встречная машина поворачивает налево через траекторию эго','intersection',[A('car_1','car','turn_left',placement=L('intersection','oncoming_approach'))]),
 S('Автомобиль впереди поворачивает направо на перекрёстке','intersection',[A('car_1','car','turn_right',placement=L('intersection','ahead_of_ego'))]),
 S('На нерегулируемом перекрёстке две машины одновременно начинают поворот налево','intersection',[A('car_1','car','turn_left',placement=L('intersection','from_left_approach')),A('car_2','car','turn_left',placement=L('intersection','from_right_approach'))],environment={'junction':'uncontrolled'},comments='Одновременность нуждается в общем trigger group.'),
 S('Встречный автомобиль выезжает на полосу эго для обгона','oncoming',[A('car_1','car','overtake',placement=L('ego_lane','from_oncoming_lane'))],paraphrase='Машина со встречного направления начинает обгон по полосе эго.'),
 S('Встречная машина обгоняет автобус и возвращается в свою полосу','oncoming',[A('bus_1','bus','drive',placement=L('oncoming_lane','ahead_of_ego')),A('car_1','car','overtake',placement=L('actor','behind','bus_1'))],comments='Возврат в полосу пока не выразим одним манёвром.'),
 S('Автомобиль со встречной полосы поворачивает налево перед эго','oncoming',[A('car_1','car','turn_left',placement=L('intersection','oncoming_approach'))]),
 S('Пешеход выходит из-за автобуса, пока встречная машина начинает обгон','composite',[A('bus_1','bus',state='stopped',role='occluder',placement=L('bus_stop','ahead_of_ego')),A('ped_1','pedestrian','cross_road',placement=L('actor','behind','bus_1')),A('car_1','car','overtake',placement=L('oncoming_lane','ahead_of_ego'))],paraphrase='Смоделируй встречный обгон одновременно с выходом человека из-за остановившегося автобуса.',comments='Одновременность должна быть формализована дополнительным полем.'),
 S('Когда эго поравняется с автобусом, из-за него выбегает пешеход, а встречный автомобиль начинает обгон','composite',[A('bus_1','bus',state='stopped',role='occluder',placement=L('bus_stop','ahead_of_ego')),A('ped_1','pedestrian','cross_road',placement=L('actor','behind','bus_1'),trigger=T('ego_aligned_with_actor','bus_1')),A('car_1','car','overtake',placement=L('oncoming_lane','ahead_of_ego'),trigger=T('ego_aligned_with_actor','bus_1'))],paraphrase='В момент проезда мимо автобуса пешеход появляется из-за него и машина со встречки обгоняет.'),
 S('Лидер тормозит, а автомобиль справа одновременно перестраивается перед эго','composite',[A('car_1','car','brake',placement=L('ego_lane','ahead_of_ego')),A('car_2','car','cut_in',placement=L('ego_lane','merge_from_adjacent',side='right'))],comments='Одновременность пока не закодирована.'),
 S('Пешеход пересекает зебру, а машина перед эго останавливается перед переходом','composite',[A('ped_1','pedestrian','cross_road',placement=L('crosswalk','nearest_on_ego_path')),A('car_1','car','stop',placement=L('crosswalk','before_on_ego_path'))]),
 S('На перекрёстке встречный автомобиль поворачивает налево, а пешеход начинает переход по зебре','composite',[A('car_1','car','turn_left',placement=L('intersection','oncoming_approach')),A('ped_1','pedestrian','cross_road',placement=L('crosswalk','nearest_to_intersection'))]),
]
assert len(rows)==36
# Deterministic split by independent semantic group: 24,6,6.
# Ensure each class is represented in each split where feasible, by round-robin within class.
groups=collections.defaultdict(list)
for i,r in enumerate(rows):groups[r['scenario_class']].append(i)
# hold out one example per class for dev and test (7 classes -> 7+7), others few-shot.
dev=[]; test=[]
for cl,ids in groups.items():
    if len(ids)>=3:
        dev.append(ids[-2]);test.append(ids[-1])
# currently 7 classes? include all, few shot 22, dev7, test7
print('Classes:', {k:len(v) for k,v in groups.items()})
assert len(dev)==len(test)==7
records=[]
for i,r in enumerate(rows,1):
    split='dev' if i-1 in dev else 'test' if i-1 in test else 'few_shot_pool'
    base={'request_id':f'req_{i:03d}_a','scenario_group_id':f'group_{i:03d}', 'paraphrase_group_id':f'group_{i:03d}', 'text':r['text'], 'scenario_class':r['scenario_class'], 'language':'ru','source_type':'synthetic_author_generated' if i>1 else 'user_supplied_example_adapted', 'split':split, 'complexity':r['complexity'], 'reference_dsl':r['draft_dsl'], 'dsl_version':'0.1-draft', 'annotation_status':'needs_expert_review', 'review_notes':r['notes']}
    records.append(base)
    if r['paraphrase']:
        alt=base.copy();alt['request_id']=f'req_{i:03d}_b';alt['text']=r['paraphrase'];alt['source_type']='synthetic_paraphrase';records.append(alt)
# Keep the equivalent left-turn requests in the original few-shot example's group.
records_by_id = {record['request_id']: record for record in records}
canonical = records_by_id['req_026_a']
duplicate = records_by_id['req_031_a']
assert duplicate['reference_dsl'] == canonical['reference_dsl']
for key in ('scenario_group_id', 'paraphrase_group_id', 'scenario_class', 'split'):
    duplicate[key] = canonical[key]
# Fix self-reference trigger example to reference ego, intentionally documented correction from semantic check.
for rec in records:
    if rec['scenario_group_id']=='group_018':
        rec['reference_dsl']=json.loads(json.dumps(rec['reference_dsl']))
        rec['reference_dsl']['actors'][0]['trigger']['reference_actor']='ego'
        rec['review_notes']='Триггер сближения использует ego; точный порог не определён.'
# Additional metadata: avoid false provenance: remains {} pending spans.
# Ensure syntactic and referential validation and splits separated.
ids=set(); groupsplits=collections.defaultdict(set)
reference_splits=collections.defaultdict(set)
for r in records:
    assert r['request_id'] not in ids;ids.add(r['request_id'])
    groupsplits[r['scenario_group_id']].add(r['split'])
    d=r['reference_dsl'];assert d['operation']=='add' and d['actors']
    reference_splits[json.dumps(d, sort_keys=True)].add(r['split'])
    actor_ids=[a['id'] for a in d['actors']]; assert len(set(actor_ids))==len(actor_ids)
    for a in d['actors']:
        for ref in [a.get('placement',{}).get('reference_actor'),a.get('trigger',{}).get('reference_actor')]:
            assert ref is None or ref=='ego' or ref in actor_ids,(r['request_id'],ref)
        if 'speed_mps' in a: assert len(a['speed_mps'])==2 and 0<=a['speed_mps'][0]<=a['speed_mps'][1]
assert all(len(v)==1 for v in groupsplits.values())
assert all(len(v)==1 for v in reference_splits.values())
(P/'data').mkdir(exist_ok=True)
with (P/'data'/'scenarios.jsonl').open('w',encoding='utf-8') as f:
    for r in records:f.write(json.dumps(r,ensure_ascii=False)+'\n')
for split in ['few_shot_pool','dev','test']:
    with (P/'data'/f'{split}.jsonl').open('w',encoding='utf-8') as f:
        for r in records:
            if r['split']==split:f.write(json.dumps(r,ensure_ascii=False)+'\n')
summary=collections.Counter(r['split'] for r in records)
classes=collections.Counter(r['scenario_class'] for r in records)
print('Count',len(records),'groups',len(groupsplits),'splits',dict(summary),'classes',dict(classes))
(P/'reports'/'corpus_summary.md').write_text('# Предварительный EDA синтетического корпуса CHASSIS\n\n'
    '**Статус:** демонстрационные синтетические записи, НЕ независимая выборка реальных запросов инженеров и НЕ экспертно утверждённая gold-разметка.\n\n'
    f'- Записей: **{len(records)}**, независимых семантических групп: **{len(groupsplits)}**.\n'
    + ''.join(f'- `{k}`: **{v}** записей.\n' for k,v in summary.items())
    + '\n## Классы\n\n' + ''.join(f'- `{k}`: {v} записей.\n' for k,v in sorted(classes.items()))
    + '\n## Проблемы качества / EDA-выводы\n\n'
    '- Все DSL сформированы по проектной схеме `0.1-draft` и требуют экспертной проверки.\n'
    '- `assumptions` и `provenance` пока пустые: разметка привязки атрибутов к фрагментам текста не выполнена.\n'
    '- Есть случаи, которые требуют расширения DSL: синхронизация манёвров, многофазное движение, направление пересечения.\n'
    '- Значение скорости пешехода 5 м/с взято из пользовательского примера; следует валидировать физическую допустимость отдельно, не менять значение молча.\n'
    '- Разбивка выполнена по `scenario_group_id`, так что перефразировки не пересекаются между сплитами.\n'
    '- Синтетический корпус годится для отладки формата, парсера и EDA-кода, но не для объективной итоговой оценки качества на реальных запросах.\n',encoding='utf-8')
