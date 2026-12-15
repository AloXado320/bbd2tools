#!/usr/bin/env python3
import ast
import binascii
import io
import pprint
import struct
import sys


# ============================================================================
# JVM Opcodes & Comment Helpers (merged from opcodes.py)
# ============================================================================

def no_comment(cf, code, args):
    code += ' ' * max(1, 30 - len(code)) + '#'
    return code


def constpool_comment(cf, code, args):
    code = no_comment(cf, code, args) + ' '
    att = cf['05_cp_info'][args[0]]
    tag = att['01_tag']
    if tag == 1:  # CONSTANT_Utf8
        code += att['03_bytes']
    elif tag in (3, 4, 5, 6, 8):  # Integer, Float, Long, Double, String
        code += str(att['00_value'])
    elif tag == 7:  # CONSTANT_Class
        code += cf['05_cp_info'][att['02_name_index']]['03_bytes']
    elif tag in (9, 10, 11, 17, 18):  # Fieldref, Methodref, InterfaceMethodref, Dynamic, InvokeDynamic
        att = cf['05_cp_info'][att['03_name_and_type_index']]
        code += (
            cf['05_cp_info'][att['02_name_index']]['03_bytes']
            + cf['05_cp_info'][att['03_descriptor_index']]['03_bytes']
        )
    elif tag == 12:  # CONSTANT_NameAndType
        code += (
            cf['05_cp_info'][att['02_name_index']]['03_bytes']
            + cf['05_cp_info'][att['03_descriptor_index']]['03_bytes']
        )
    else:
        sys.stderr.write('unrecognised tag for comment %d\n' % tag)
    return code


COMMENT_FUNCS = {
    'no_comment': no_comment,
    'constpool_comment': constpool_comment,
}

OPCODES_RAW = [line.strip().split() for line in """00 nop 0x 0 no_comment
01 aconst_null 0x 0 no_comment
02 iconst_m1 0x 0 no_comment
03 iconst_0 0x 0 no_comment
04 iconst_1 0x 0 no_comment
05 iconst_2 0x 0 no_comment
06 iconst_3 0x 0 no_comment
07 iconst_4 0x 0 no_comment
08 iconst_5 0x 0 no_comment
09 lconst_0 0x 0 no_comment
10 lconst_1 0x 0 no_comment
11 fconst_0 0x 0 no_comment
12 fconst_1 0x 0 no_comment
13 fconst_2 0x 0 no_comment
14 dconst_0 0x 0 no_comment
15 dconst_1 0x 0 no_comment
16 bipush B 1 no_comment
17 sipush >h 2 no_comment
18 ldc B 1 constpool_comment
19 ldc_w >h 2 constpool_comment
20 ldc2_w >h 2 constpool_comment
21 iload B 1 no_comment
22 lload B 1 no_comment
23 fload B 1 no_comment
24 dload B 1 no_comment
25 aload B 1 no_comment
26 iload_0 0x 0 no_comment
27 iload_1 0x 0 no_comment
28 iload_2 0x 0 no_comment
29 iload_3 0x 0 no_comment
30 lload_0 0x 0 no_comment
31 lload_1 0x 0 no_comment
32 lload_2 0x 0 no_comment
33 lload_3 0x 0 no_comment
34 fload_0 0x 0 no_comment
35 fload_1 0x 0 no_comment
36 fload_2 0x 0 no_comment
37 fload_3 0x 0 no_comment
38 dload_0 0x 0 no_comment
39 dload_1 0x 0 no_comment
40 dload_2 0x 0 no_comment
41 dload_3 0x 0 no_comment
42 aload_0 0x 0 no_comment
43 aload_1 0x 0 no_comment
44 aload_2 0x 0 no_comment
45 aload_3 0x 0 no_comment
46 iaload 0x 0 no_comment
47 laload 0x 0 no_comment
48 faload 0x 0 no_comment
49 daload 0x 0 no_comment
50 aaload 0x 0 no_comment
51 baload 0x 0 no_comment
52 caload 0x 0 no_comment
53 saload 0x 0 no_comment
54 istore B 1 no_comment
55 lstore B 1 no_comment
56 fstore B 1 no_comment
57 dstore B 1 no_comment
58 astore B 1 no_comment
59 istore_0 0x 0 no_comment
60 istore_1 0x 0 no_comment
61 istore_2 0x 0 no_comment
62 istore_3 0x 0 no_comment
63 lstore_0 0x 0 no_comment
64 lstore_1 0x 0 no_comment
65 lstore_2 0x 0 no_comment
66 lstore_3 0x 0 no_comment
67 fstore_0 0x 0 no_comment
68 fstore_1 0x 0 no_comment
69 fstore_2 0x 0 no_comment
70 fstore_3 0x 0 no_comment
71 dstore_0 0x 0 no_comment
72 dstore_1 0x 0 no_comment
73 dstore_2 0x 0 no_comment
74 dstore_3 0x 0 no_comment
75 astore_0 0x 0 no_comment
76 astore_1 0x 0 no_comment
77 astore_2 0x 0 no_comment
78 astore_3 0x 0 no_comment
79 iastore 0x 0 no_comment
80 lastore 0x 0 no_comment
81 fastore 0x 0 no_comment
82 dastore 0x 0 no_comment
83 aastore 0x 0 no_comment
84 bastore 0x 0 no_comment
85 castore 0x 0 no_comment
86 sastore 0x 0 no_comment
87 pop 0x 0 no_comment
88 pop2 0x 0 no_comment
089 dup 0x 0 no_comment
090 dup_x1 0x 0 no_comment
091 dup_x2 0x 0 no_comment
092 dup2 0x 0 no_comment
093 dup2_x1 0x 0 no_comment
094 dup2_x2 0x 0 no_comment
095 swap 0x 0 no_comment
096 iadd 0x 0 no_comment
097 ladd 0x 0 no_comment
098 fadd 0x 0 no_comment
099 dadd 0x 0 no_comment
100 isub 0x 0 no_comment
101 lsub 0x 0 no_comment
102 fsub 0x 0 no_comment
103 dsub 0x 0 no_comment
104 imul 0x 0 no_comment
105 lmul 0x 0 no_comment
106 fmul 0x 0 no_comment
107 dmul 0x 0 no_comment
108 idiv 0x 0 no_comment
109 ldiv 0x 0 no_comment
110 fdiv 0x 0 no_comment
111 ddiv 0x 0 no_comment
112 irem 0x 0 no_comment
113 lrem 0x 0 no_comment
114 frem 0x 0 no_comment
115 drem 0x 0 no_comment
116 ineg 0x 0 no_comment
117 lneg 0x 0 no_comment
118 fneg 0x 0 no_comment
119 dneg 0x 0 no_comment
120 ishl 0x 0 no_comment
121 lshl 0x 0 no_comment
122 ishr 0x 0 no_comment
123 lshr 0x 0 no_comment
124 iushr 0x 0 no_comment
125 lushr 0x 0 no_comment
126 iand 0x 0 no_comment
127 land 0x 0 no_comment
128 ior 0x 0 no_comment
129 lor 0x 0 no_comment
130 ixor 0x 0 no_comment
131 lxor 0x 0 no_comment
132 iinc BB 2 no_comment
133 i2l 0x 0 no_comment
134 i2f 0x 0 no_comment
135 i2d 0x 0 no_comment
136 l2i 0x 0 no_comment
137 l2f 0x 0 no_comment
138 l2d 0x 0 no_comment
139 f2i 0x 0 no_comment
140 f2l 0x 0 no_comment
141 f2d 0x 0 no_comment
142 d2i 0x 0 no_comment
143 d2l 0x 0 no_comment
144 d2f 0x 0 no_comment
145 i2b 0x 0 no_comment
146 i2c 0x 0 no_comment
147 i2s 0x 0 no_comment
148 lcmp 0x 0 no_comment
149 fcmpl 0x 0 no_comment
150 fcmpg 0x 0 no_comment
151 dcmpl 0x 0 no_comment
152 dcmpg 0x 0 no_comment
153 ifeq >h 2 no_comment
154 ifne >h 2 no_comment
155 iflt >h 2 no_comment
156 ifge >h 2 no_comment
157 ifgt >h 2 no_comment
158 ifle >h 2 no_comment
159 if_icmpeq >h 2 no_comment
160 if_icmpne >h 2 no_comment
161 if_icmplt >h 2 no_comment
162 if_icmpge >h 2 no_comment
163 if_icmpgt >h 2 no_comment
164 if_icmple >h 2 no_comment
165 if_acmpeq >h 2 no_comment
166 if_acmpne >h 2 no_comment
167 goto >h 2 no_comment
168 jsr >h 2 no_comment
169 ret B 1 no_comment
170 tableswitch * -1 no_comment
171 lookupswitch * -1 no_comment
172 ireturn 0x 0 no_comment
173 lreturn 0x 0 no_comment
174 freturn 0x 0 no_comment
175 dreturn 0x 0 no_comment
176 areturn 0x 0 no_comment
177 return 0x 0 no_comment
178 getstatic >h 2 constpool_comment
179 putstatic >h 2 constpool_comment
180 getfield >h 2 constpool_comment
181 putfield >h 2 constpool_comment
182 invokevirtual >h 2 constpool_comment
183 invokespecial >h 2 constpool_comment
184 invokestatic >h 2 constpool_comment
185 invokeinterface >hbx 4 constpool_comment
186 invokedynamic >h2x 4 constpool_comment
187 new >h 2 constpool_comment
188 newarray B 1 no_comment
189 anewarray >h 2 constpool_comment
190 arraylength 0x 0 no_comment
191 athrow 0x 0 no_comment
192 checkcast >h 2 constpool_comment
193 instanceof >h 2 constpool_comment
194 monitorenter 0x 0 no_comment
195 monitorexit 0x 0 no_comment
196 wide * -1 no_comment
197 multianewarray >hB 3 no_comment
198 ifnull >h 2 no_comment
199 ifnonnull >h 2 no_comment
200 goto_w >i 4 no_comment
201 jsr_w >i 4 no_comment
202 breakpoint 0x 0 no_comment
254 impdep1 0x 0 no_comment
255 impdep2 0x 0 no_comment""".split('\n')]

# code2mnem: {code: (mnem, fmt, plen, comment_method)}
code2mnem = {
    int(oc[0]): (oc[1], oc[2], int(oc[3]), COMMENT_FUNCS[oc[4]])
    for oc in OPCODES_RAW
}

# mnem2code: {mnem: (code, fmt, plen)}
mnem2code = {
    oc[1]: (int(oc[0]), oc[2], int(oc[3]))
    for oc in OPCODES_RAW
}


# ============================================================================
# Classfile Disassembler & Assembler
# ============================================================================

def addLineNums(codeatt, linenumatt):
    pc2ln = {}
    for lnt in linenumatt['04_line_number_table']:
        pc2ln[lnt['01_start_pc']] = '%4d' % lnt['02_line_number']

    codes = []
    for line in codeatt['06_code']:
        pc, ln, code = line.split(':', 2)
        ln = pc2ln.get(int(pc), ln)
        codes.append('%s:%s:%s' % (pc, ln, code))
    codeatt['06_code'] = codes


def parseAttribute(att, info, cf):
    name = att['00_attribute_name']
    if name == 'Code':
        att['03_max_stack'] = struct.unpack('>h', info[:2])[0]
        att['04_max_locals'] = struct.unpack('>h', info[2:4])[0]
        att['05_code_length'] = struct.unpack('>i', info[4:8])[0]
        att['06_code'] = []
        i = 8
        while i < 8 + att['05_code_length']:
            opsize = 0
            mnem, fmt, plen, add_comment = code2mnem[info[i]]
            opsize += 1
            if mnem == 'lookupswitch':
                while (i + opsize - 8) % 4 != 0:
                    opsize += 1
                args = struct.unpack('>2i', info[i + opsize:i + opsize + 8])
                args += struct.unpack(
                    '>%di' % (args[1] * 2),
                    info[i + opsize + 8:i + opsize + 8 + (args[1] * 8)],
                )
                opsize += 8 + (args[1] * 8)
            elif mnem == 'tableswitch':
                while (i + opsize - 8) % 4 != 0:
                    opsize += 1
                args = struct.unpack('>3i', info[i + opsize:i + opsize + 12])
                offsets = args[2] - args[1] + 1
                args += struct.unpack(
                    '>%di' % offsets,
                    info[i + opsize + 12:i + opsize + 12 + (offsets * 4)],
                )
                opsize += 12 + (offsets * 4)
            elif mnem == 'wide':
                args = struct.unpack('>Bh', info[i + 1:i + 4])
                opsize += 3
                if code2mnem[args[0]][0] == 'iinc':
                    args += struct.unpack('>h', info[i + 4:i + 6])
                    opsize += 2
            else:
                args = struct.unpack(fmt, info[i + 1:i + 1 + plen])
                opsize += plen

            code = '%4d:   ?:%s' % (i - 8, mnem)
            for arg in args:
                code += ' ' + str(arg)
            att['06_code'].append(add_comment(cf, code, args))
            i += opsize

        att['07_exception_table_length'] = struct.unpack('>h', info[i:i + 2])[0]
        i += 2
        att['08_exception_table'] = []
        for _ in range(att['07_exception_table_length']):
            et = {
                '01_start_pc': struct.unpack('>h', info[i:i + 2])[0],
                '02_end_pc': struct.unpack('>h', info[i + 2:i + 4])[0],
                '03_handler_pc': struct.unpack('>h', info[i + 4:i + 6])[0],
                '04_catch_type': struct.unpack('>h', info[i + 6:i + 8])[0],
            }
            i += 8
            att['08_exception_table'].append(et)

        att['09_attributes_count'] = struct.unpack('>h', info[i:i + 2])[0]
        i += 2
        att['10_attribute_info'] = []
        for _ in range(att['09_attributes_count']):
            attai = {}
            attai['01_attribute_name_index'] = struct.unpack('>h', info[i:i + 2])[0]
            attai['00_attribute_name'] = cf['05_cp_info'][attai['01_attribute_name_index']]['03_bytes']
            attai['02_attribute_length'] = struct.unpack('>i', info[i + 2:i + 6])[0]
            parseAttribute(attai, info[i + 6:i + 6 + attai['02_attribute_length']], cf)
            i += 6 + attai['02_attribute_length']
            att['10_attribute_info'].append(attai)
            if attai['00_attribute_name'] == 'LineNumberTable':
                addLineNums(att, attai)

    elif name == 'LineNumberTable':
        att['03_line_number_table_length'] = struct.unpack('>h', info[:2])[0]
        i = 2
        att['04_line_number_table'] = []
        for _ in range(att['03_line_number_table_length']):
            lnt = {
                '01_start_pc': struct.unpack('>h', info[i:i + 2])[0],
                '02_line_number': struct.unpack('>h', info[i + 2:i + 4])[0],
            }
            i += 4
            att['04_line_number_table'].append(lnt)

    elif name == 'LocalVariableTable':
        att['03_local_variable_table_length'] = struct.unpack('>h', info[:2])[0]
        i = 2
        att['04_local_variable_table'] = []
        for _ in range(att['03_local_variable_table_length']):
            lvt = {
                '01_start_pc': struct.unpack('>h', info[i:i + 2])[0],
                '02_length': struct.unpack('>h', info[i + 2:i + 4])[0],
                '03_name_index': struct.unpack('>h', info[i + 4:i + 6])[0],
                '04_descriptor_index': struct.unpack('>h', info[i + 6:i + 8])[0],
                '05_index': struct.unpack('>h', info[i + 8:i + 10])[0],
            }
            lvt['00_name'] = (
                cf['05_cp_info'][lvt['04_descriptor_index']]['03_bytes']
                + ' '
                + cf['05_cp_info'][lvt['03_name_index']]['03_bytes']
            )
            i += 10
            att['04_local_variable_table'].append(lvt)

    elif name == 'LocalVariableTypeTable':
        att['03_local_variable_type_table_length'] = struct.unpack('>h', info[:2])[0]
        i = 2
        att['04_local_variable_type_table'] = []
        for _ in range(att['03_local_variable_type_table_length']):
            lvtt = {
                '01_start_pc': struct.unpack('>h', info[i:i + 2])[0],
                '02_length': struct.unpack('>h', info[i + 2:i + 4])[0],
                '03_name_index': struct.unpack('>h', info[i + 4:i + 6])[0],
                '04_signature_index': struct.unpack('>h', info[i + 6:i + 8])[0],
                '05_index': struct.unpack('>h', info[i + 8:i + 10])[0],
            }
            lvtt['00_name'] = (
                cf['05_cp_info'][lvtt['04_signature_index']]['03_bytes']
                + ' '
                + cf['05_cp_info'][lvtt['03_name_index']]['03_bytes']
            )
            i += 10
            att['04_local_variable_type_table'].append(lvtt)

    elif name == 'Signature':
        att['03_signature_index'] = struct.unpack('>h', info[:2])[0]
        att['00_signature'] = cf['05_cp_info'][att['03_signature_index']]['03_bytes']

    elif name == 'Exceptions':
        att['03_number_of_exceptions'] = struct.unpack('>h', info[:2])[0]
        i = 2
        att['04_exception_index_table'] = []
        for _ in range(att['03_number_of_exceptions']):
            eit = {'01_exception_index': struct.unpack('>h', info[i:i + 2])[0]}
            eit['00_exception_name'] = cf['05_cp_info'][
                cf['05_cp_info'][eit['01_exception_index']]['02_name_index']
            ]['03_bytes']
            i += 2
            att['04_exception_index_table'].append(eit)

    elif name == 'ConstantValue':
        att['01_constantvalue_index'] = struct.unpack('>h', info[:2])[0]
        att['00_attribute_value'] = cf['05_cp_info'][att['01_constantvalue_index']]['00_value']

    elif name == 'SourceFile':
        att['03_sourcefile_index'] = struct.unpack('>h', info[:2])[0]
        att['00_sourcefile'] = cf['05_cp_info'][att['03_sourcefile_index']]['03_bytes']

    elif name == 'Deprecated':
        pass

    elif name == 'RuntimeVisibleAnnotations':
        att['03_runtimevisibleannotations_num'] = struct.unpack('>h', info[:2])[0]
        i = 2
        att['04_runtimevisibleannotations_table'] = []
        for _ in range(att['03_runtimevisibleannotations_num']):
            an = {}
            i += parseAnnotation(an, info[i:], cf)
            att['04_runtimevisibleannotations_table'].append(an)

    elif name == 'StackMapTable':
        att['03_number_of_entries'] = struct.unpack('>h', info[:2])[0]
        i = 2
        att['04_entries'] = []
        for _ in range(att['03_number_of_entries']):
            frame = {}
            i += parseStackMapFrame(frame, info[i:])
            att['04_entries'].append(frame)

    elif name == 'InnerClasses':
        att['03_number_of_classes'] = struct.unpack('>h', info[:2])[0]
        i = 2
        att['04_classes'] = []
        for _ in range(att['03_number_of_classes']):
            inner_class = {
                '00_inner_class_info_index': struct.unpack('>h', info[i:i + 2])[0],
                '01_outer_class_info_index': struct.unpack('>h', info[i + 2:i + 4])[0],
                '02_inner_name_index': struct.unpack('>h', info[i + 4:i + 6])[0],
                '03_inner_class_access_flags': struct.unpack('>h', info[i + 6:i + 8])[0],
            }
            i += 8
            att['04_classes'].append(inner_class)

    else:
        att['03_info'] = info


def parseAnnotation(an, info, cf):
    an['01_type_index'] = struct.unpack('>h', info[:2])[0]
    an['00_type'] = cf['05_cp_info'][an['01_type_index']]['03_bytes']
    an['02_num_element_value_pairs'] = struct.unpack('>h', info[2:4])[0]
    an['03_element_value_pairs'] = []
    i = 4
    for _ in range(an['02_num_element_value_pairs']):
        el = {}
        el['01_element_name_index'] = struct.unpack('>h', info[i:i + 2])[0]
        el['00_name'] = cf['05_cp_info'][el['01_element_name_index']]['03_bytes']
        el['02_element_value'] = {}
        i += 2 + parseElementValue(el['02_element_value'], info[i + 2:], cf)
        an['03_element_value_pairs'].append(el)
    return i


def parseElementValue(ev, info, cf):
    ev['01_tag'] = info[0]
    tag_char = chr(ev['01_tag'])
    if tag_char in 'BCDFIJSZs':
        ev['02_element_value_index'] = struct.unpack('>h', info[1:3])[0]
        if tag_char == 'I':
            ev['02_element_value'] = cf['05_cp_info'][ev['02_element_value_index']]['02_bytes']
        elif tag_char == 's':
            ev['02_element_value'] = cf['05_cp_info'][ev['02_element_value_index']]['03_bytes']
        else:
            ev['02_element_value'] = cf['05_cp_info'][ev['02_element_value_index']].get('00_value')
        return 3
    elif tag_char == 'e':
        ev['02_type_name_index'] = struct.unpack('>h', info[1:3])[0]
        ev['02_const_name_index'] = struct.unpack('>h', info[3:5])[0]
        ev['02_type_name'] = cf['05_cp_info'][ev['02_type_name_index']]['03_bytes']
        ev['02_const_name'] = cf['05_cp_info'][ev['02_const_name_index']]['03_bytes']
        return 5
    elif tag_char == 'c':
        ev['02_class_info_index'] = struct.unpack('>h', info[1:3])[0]
        ev['02_class_info'] = cf['05_cp_info'][ev['02_class_info_index']]['03_bytes']
        return 3
    elif tag_char == '@':
        ev['02_annotation'] = {}
        return 1 + parseAnnotation(ev['02_annotation'], info[1:], cf)
    elif tag_char == '[':
        ev['02_num_values'] = struct.unpack('>h', info[1:3])[0]
        ev['03_values'] = []
        i = 3
        for _ in range(ev['02_num_values']):
            ev2 = {}
            i += parseElementValue(ev2, info[i:], cf)
            ev['03_values'].append(ev2)
        return i
    else:
        raise ValueError(f'Unknown element value tag: {tag_char}')


def parseStackMapFrame(frame, info):
    frame['00_frame_type'] = struct.unpack('B', info[:1])[0]
    i = 1
    if frame['00_frame_type'] <= 63:  # SAME frame
        pass
    elif frame['00_frame_type'] <= 127:  # SAME_LOCALS_1_STACK_ITEM frame
        frame['01_stack'] = parseVerificationTypeInfo(info[i:])
        i += frame['01_stack']['00_size']
    elif frame['00_frame_type'] == 247:  # SAME_LOCALS_1_STACK_ITEM_EXTENDED
        frame['01_offset_delta'] = struct.unpack('>h', info[i:i + 2])[0]
        i += 2
        frame['02_stack'] = parseVerificationTypeInfo(info[i:])
        i += frame['02_stack']['00_size']
    elif 248 <= frame['00_frame_type'] <= 250:  # CHOP frame
        frame['01_offset_delta'] = struct.unpack('>h', info[i:i + 2])[0]
        i += 2
    elif frame['00_frame_type'] == 251:  # SAME_FRAME_EXTENDED
        frame['01_offset_delta'] = struct.unpack('>h', info[i:i + 2])[0]
        i += 2
    elif 252 <= frame['00_frame_type'] <= 254:  # APPEND frame
        frame['01_offset_delta'] = struct.unpack('>h', info[i:i + 2])[0]
        i += 2
        frame['02_locals'] = []
        for _ in range(frame['00_frame_type'] - 251):
            local = parseVerificationTypeInfo(info[i:])
            frame['02_locals'].append(local)
            i += local['00_size']
    elif frame['00_frame_type'] == 255:  # FULL_FRAME
        frame['01_offset_delta'] = struct.unpack('>h', info[i:i + 2])[0]
        i += 2
        frame['02_number_of_locals'] = struct.unpack('>h', info[i:i + 2])[0]
        i += 2
        frame['03_locals'] = []
        for _ in range(frame['02_number_of_locals']):
            local = parseVerificationTypeInfo(info[i:])
            frame['03_locals'].append(local)
            i += local['00_size']
        frame['04_number_of_stack_items'] = struct.unpack('>h', info[i:i + 2])[0]
        i += 2
        frame['05_stack'] = []
        for _ in range(frame['04_number_of_stack_items']):
            stack_item = parseVerificationTypeInfo(info[i:])
            frame['05_stack'].append(stack_item)
            i += stack_item['00_size']
    return i


def parseVerificationTypeInfo(info):
    vti = {'01_tag': struct.unpack('B', info[:1])[0]}
    if vti['01_tag'] in (7, 8):  # ITEM_Object, ITEM_Uninitialized
        vti['02_cpool_index'] = struct.unpack('>h', info[1:3])[0]
        vti['00_size'] = 3
    else:
        vti['00_size'] = 1
    return vti


def writeVerificationTypeInfo(vti):
    result = struct.pack('B', vti['01_tag'])
    if vti['01_tag'] in (7, 8):  # ITEM_Object, ITEM_Uninitialized
        result += struct.pack('>h', vti['02_cpool_index'])
    return result


def writeAttribute(att, linenum_cp_index=None):
    result = b''
    name = att['00_attribute_name']

    if name == 'Code':
        result += struct.pack('>h', att['03_max_stack'])
        result += struct.pack('>h', att['04_max_locals'])
        code = writeCode(att, linenum_cp_index)
        result += struct.pack('>i', len(code))
        result += code
        result += struct.pack('>h', len(att['08_exception_table']))
        for et in att['08_exception_table']:
            result += struct.pack('>h', et['01_start_pc'])
            result += struct.pack('>h', et['02_end_pc'])
            result += struct.pack('>h', et['03_handler_pc'])
            result += struct.pack('>h', et['04_catch_type'])
        result += struct.pack('>h', len(att['10_attribute_info']))
        for attai in att['10_attribute_info']:
            result += writeAttribute(attai, linenum_cp_index)

    elif name == 'LineNumberTable':
        result += struct.pack('>h', len(att['04_line_number_table']))
        for lnt in att['04_line_number_table']:
            result += struct.pack('>h', lnt['01_start_pc'])
            result += struct.pack('>h', lnt['02_line_number'])

    elif name == 'LocalVariableTable':
        result += struct.pack('>h', len(att['04_local_variable_table']))
        for lvt in att['04_local_variable_table']:
            result += struct.pack('>h', lvt['01_start_pc'])
            result += struct.pack('>h', lvt['02_length'])
            result += struct.pack('>h', lvt['03_name_index'])
            result += struct.pack('>h', lvt['04_descriptor_index'])
            result += struct.pack('>h', lvt['05_index'])

    elif name == 'LocalVariableTypeTable':
        result += struct.pack('>h', len(att['04_local_variable_type_table']))
        for lvtt in att['04_local_variable_type_table']:
            result += struct.pack('>h', lvtt['01_start_pc'])
            result += struct.pack('>h', lvtt['02_length'])
            result += struct.pack('>h', lvtt['03_name_index'])
            result += struct.pack('>h', lvtt['04_signature_index'])
            result += struct.pack('>h', lvtt['05_index'])

    elif name == 'Signature':
        result += struct.pack('>h', att['03_signature_index'])

    elif name == 'Exceptions':
        result += struct.pack('>h', att['03_number_of_exceptions'])
        for eit in att['04_exception_index_table']:
            result += struct.pack('>h', eit['01_exception_index'])

    elif name == 'ConstantValue':
        result += struct.pack('>h', att['01_constantvalue_index'])

    elif name == 'SourceFile':
        result += struct.pack('>h', att['03_sourcefile_index'])

    elif name == 'Deprecated':
        pass

    elif name == 'StackMapTable':
        result += struct.pack('>h', len(att['04_entries']))
        for frame in att['04_entries']:
            frame_type = frame['00_frame_type']
            result += struct.pack('B', frame_type)
            if frame_type <= 63:
                pass
            elif frame_type <= 127:
                result += writeVerificationTypeInfo(frame['01_stack'])
            elif frame_type == 247:
                result += struct.pack('>h', frame['01_offset_delta'])
                result += writeVerificationTypeInfo(frame['02_stack'])
            elif 248 <= frame_type <= 250:
                result += struct.pack('>h', frame['01_offset_delta'])
            elif frame_type == 251:
                result += struct.pack('>h', frame['01_offset_delta'])
            elif 252 <= frame_type <= 254:
                result += struct.pack('>h', frame['01_offset_delta'])
                for local in frame['02_locals']:
                    result += writeVerificationTypeInfo(local)
            elif frame_type == 255:
                result += struct.pack('>h', frame['01_offset_delta'])
                result += struct.pack('>h', len(frame['03_locals']))
                for local in frame['03_locals']:
                    result += writeVerificationTypeInfo(local)
                result += struct.pack('>h', len(frame['05_stack']))
                for stack_item in frame['05_stack']:
                    result += writeVerificationTypeInfo(stack_item)

    elif name == 'InnerClasses':
        result += struct.pack('>h', len(att['04_classes']))
        for inner_class in att['04_classes']:
            result += struct.pack('>h', inner_class['00_inner_class_info_index'])
            result += struct.pack('>h', inner_class['01_outer_class_info_index'])
            result += struct.pack('>h', inner_class['02_inner_name_index'])
            result += struct.pack('>h', inner_class['03_inner_class_access_flags'])

    else:
        result += att['03_info']

    return struct.pack('>h', att['01_attribute_name_index']) + struct.pack('>i', len(result)) + result


def writeCode(code_att, linenum_cp_index):
    bytecodes = b''
    line_number_table = []
    last_ln = '?'
    for pc_ln_code in code_att['06_code']:
        if '#' in pc_ln_code:
            pc_ln_code = pc_ln_code[:pc_ln_code.find('#')]
        pc, ln, code = [s.strip() for s in pc_ln_code.split(':', 2)]
        if ln != '?' and ln != last_ln:
            line_number_table.append({'01_start_pc': len(bytecodes), '02_line_number': int(ln)})
            last_ln = ln
        ocparams = code.split()
        opcode, fmt, _ = mnem2code[ocparams[0]]
        args = [int(ocparam) for ocparam in ocparams[1:]]
        bytecodes += struct.pack('B', opcode)
        if ocparams[0] in ('lookupswitch', 'tableswitch'):
            while len(bytecodes) % 4 != 0:
                bytecodes += b'\x00'
            fmt = '>%di' % len(args)
        elif ocparams[0] == 'wide':
            fmt = '>Bhh' if code2mnem[args[0]][0] == 'iinc' else '>Bh'
        bytecodes += struct.pack(fmt, *args)

    if len(line_number_table) > 0 and linenum_cp_index is not None:
        lntatt = {
            '00_attribute_name': 'LineNumberTable',
            '01_attribute_name_index': linenum_cp_index,
            '02_attribute_length': 2 + 4 * len(line_number_table),
            '03_line_number_table_length': len(line_number_table),
            '04_line_number_table': line_number_table,
        }
        code_att['10_attribute_info'].append(lntatt)
        for i, attai in enumerate(code_att['10_attribute_info'][:-1]):
            if attai['00_attribute_name'] == 'LineNumberTable':
                code_att['10_attribute_info'][i] = lntatt
                code_att['10_attribute_info'].pop()
                break
    return bytecodes


def decompile(data):
    if binascii.unhexlify(b'cafebabe') != data[:4]:
        raise ValueError('Invalid classfile: does not start with "cafebabe"')

    cf = {
        '01_magic': 'cafebabe',
        '02_minor_version': struct.unpack('>h', data[4:6])[0],
        '03_major_version': struct.unpack('>h', data[6:8])[0],
        '04_constant_pool_count': struct.unpack('>h', data[8:10])[0],
        '05_cp_info': [
            {'00_index': 0, '00_tag_name': 'unusable at start to get numbering working', '01_tag': 0}
        ],
    }

    i = 10
    x = 1
    while x < cf['04_constant_pool_count']:
        tag = data[i]
        result = {'00_index': x, '01_tag': tag}
        if tag == 1:  # CONSTANT_Utf8
            result['00_tag_name'] = 'CONSTANT_Utf8'
            length = struct.unpack('>h', data[i + 1:i + 3])[0]
            result['02_length'] = length
            result['03_bytes'] = data[i + 3:i + 3 + length].decode('utf-8', errors='replace')
            i += 3 + length
        elif tag == 3:  # CONSTANT_Integer
            result['00_tag_name'] = 'CONSTANT_Integer'
            result['02_bytes'] = struct.unpack('>i', data[i + 1:i + 5])[0]
            result['00_value'] = result['02_bytes']
            i += 5
        elif tag == 4:  # CONSTANT_Float
            result['00_tag_name'] = 'CONSTANT_Float'
            result['02_bytes'] = struct.unpack('>f', data[i + 1:i + 5])[0]
            result['00_value'] = result['02_bytes']
            i += 5
        elif tag in (5, 6):  # CONSTANT_Long, CONSTANT_Double
            if tag == 5:
                result['00_tag_name'] = 'CONSTANT_Long'
                result['00_value'] = struct.unpack('>q', data[i + 1:i + 9])[0]
            else:
                result['00_tag_name'] = 'CONSTANT_Double'
                result['00_value'] = struct.unpack('>d', data[i + 1:i + 9])[0]
            result['02_high_bytes'] = struct.unpack('>i', data[i + 1:i + 5])[0]
            result['03_low_bytes'] = struct.unpack('>i', data[i + 5:i + 9])[0]
            i += 9
            cf['05_cp_info'].append(result)
            x += 1
            result = {'00_index': x, '00_tag_name': 'unusable after Long/Double', '01_tag': 0}
        elif tag == 7:  # CONSTANT_Class
            result['00_tag_name'] = 'CONSTANT_Class'
            result['02_name_index'] = struct.unpack('>h', data[i + 1:i + 3])[0]
            i += 3
        elif tag == 8:  # CONSTANT_String
            result['00_tag_name'] = 'CONSTANT_String'
            result['02_string_index'] = struct.unpack('>h', data[i + 1:i + 3])[0]
            i += 3
        elif tag in (9, 10, 11):  # Fieldref, Methodref, InterfaceMethodref
            tag_names = {9: 'CONSTANT_Fieldref', 10: 'CONSTANT_Methodref', 11: 'CONSTANT_Interfaceref'}
            result['00_tag_name'] = tag_names[tag]
            result['02_class_index'] = struct.unpack('>h', data[i + 1:i + 3])[0]
            result['03_name_and_type_index'] = struct.unpack('>h', data[i + 3:i + 5])[0]
            i += 5
        elif tag == 12:  # CONSTANT_NameAndType
            result['00_tag_name'] = 'CONSTANT_NameAndType'
            result['02_name_index'] = struct.unpack('>h', data[i + 1:i + 3])[0]
            result['03_descriptor_index'] = struct.unpack('>h', data[i + 3:i + 5])[0]
            i += 5
        elif tag == 15:  # CONSTANT_MethodHandle
            result['00_tag_name'] = 'CONSTANT_MethodHandle'
            result['02_reference_kind'] = data[i + 1]
            result['03_reference_index'] = struct.unpack('>h', data[i + 2:i + 4])[0]
            i += 4
        elif tag == 16:  # CONSTANT_MethodType
            result['00_tag_name'] = 'CONSTANT_MethodType'
            result['02_descriptor_index'] = struct.unpack('>h', data[i + 1:i + 3])[0]
            i += 3
        elif tag in (17, 18):  # CONSTANT_Dynamic, CONSTANT_InvokeDynamic
            result['00_tag_name'] = 'CONSTANT_Dynamic' if tag == 17 else 'CONSTANT_InvokeDynamic'
            result['02_bootstrap_method_attr_index'] = struct.unpack('>h', data[i + 1:i + 3])[0]
            result['03_name_and_type_index'] = struct.unpack('>h', data[i + 3:i + 5])[0]
            i += 5
        elif tag in (19, 20):  # CONSTANT_Module, CONSTANT_Package
            result['00_tag_name'] = 'CONSTANT_Module' if tag == 19 else 'CONSTANT_Package'
            result['02_name_index'] = struct.unpack('>h', data[i + 1:i + 3])[0]
            i += 3
        else:
            raise ValueError(f'Unrecognised constant pool tag: {tag}')
        cf['05_cp_info'].append(result)
        x += 1

    for cp in cf['05_cp_info']:
        if cp['00_tag_name'] == 'CONSTANT_String':
            cp['00_value'] = cf['05_cp_info'][cp['02_string_index']]['03_bytes']

    cf['06_access_flags'] = struct.unpack('>h', data[i:i + 2])[0]
    i += 2
    cf['07_this_class'] = struct.unpack('>h', data[i:i + 2])[0]
    i += 2
    cf['08_super_class'] = struct.unpack('>h', data[i:i + 2])[0]
    i += 2
    cf['09_interfaces_count'] = struct.unpack('>h', data[i:i + 2])[0]
    i += 2
    cf['10_interfaces'] = struct.unpack(
        '>%dh' % cf['09_interfaces_count'],
        data[i:i + 2 * cf['09_interfaces_count']],
    )
    i += 2 * cf['09_interfaces_count']

    cf['11_fields_count'] = struct.unpack('>h', data[i:i + 2])[0]
    i += 2
    cf['12_field_info'] = []
    for _ in range(cf['11_fields_count']):
        field = {
            '01_access_flags': struct.unpack('>h', data[i:i + 2])[0],
            '02_name_index': struct.unpack('>h', data[i + 2:i + 4])[0],
            '03_descriptor_index': struct.unpack('>h', data[i + 4:i + 6])[0],
            '04_attributes_count': struct.unpack('>h', data[i + 6:i + 8])[0],
            '05_attribute_info': [],
        }
        field['00_field_name'] = cf['05_cp_info'][field['02_name_index']]['03_bytes']
        i += 8
        for _ in range(field['04_attributes_count']):
            ai = {}
            ai['01_attribute_name_index'] = struct.unpack('>h', data[i:i + 2])[0]
            ai['00_attribute_name'] = cf['05_cp_info'][ai['01_attribute_name_index']]['03_bytes']
            ai['02_attribute_length'] = struct.unpack('>i', data[i + 2:i + 6])[0]
            parseAttribute(ai, data[i + 6:i + 6 + ai['02_attribute_length']], cf)
            i += 6 + ai['02_attribute_length']
            field['05_attribute_info'].append(ai)
        cf['12_field_info'].append(field)

    cf['13_methods_count'] = struct.unpack('>h', data[i:i + 2])[0]
    i += 2
    cf['14_method_info'] = []
    for _ in range(cf['13_methods_count']):
        method = {
            '01_access_flags': struct.unpack('>h', data[i:i + 2])[0],
            '02_name_index': struct.unpack('>h', data[i + 2:i + 4])[0],
            '03_descriptor_index': struct.unpack('>h', data[i + 4:i + 6])[0],
            '04_attributes_count': struct.unpack('>h', data[i + 6:i + 8])[0],
            '05_attribute_info': [],
        }
        method['00_method_name'] = (
            cf['05_cp_info'][method['02_name_index']]['03_bytes']
            + cf['05_cp_info'][method['03_descriptor_index']]['03_bytes']
        )
        i += 8
        for _ in range(method['04_attributes_count']):
            ai = {}
            ai['01_attribute_name_index'] = struct.unpack('>h', data[i:i + 2])[0]
            ai['00_attribute_name'] = cf['05_cp_info'][ai['01_attribute_name_index']]['03_bytes']
            ai['02_attribute_length'] = struct.unpack('>i', data[i + 2:i + 6])[0]
            parseAttribute(ai, data[i + 6:i + 6 + ai['02_attribute_length']], cf)
            i += 6 + ai['02_attribute_length']
            method['05_attribute_info'].append(ai)
        cf['14_method_info'].append(method)

    cf['15_attributes_count'] = struct.unpack('>h', data[i:i + 2])[0]
    i += 2
    cf['16_attribute_info'] = []
    for _ in range(cf['15_attributes_count']):
        ai = {}
        ai['01_attribute_name_index'] = struct.unpack('>h', data[i:i + 2])[0]
        ai['00_attribute_name'] = cf['05_cp_info'][ai['01_attribute_name_index']]['03_bytes']
        ai['02_attribute_length'] = struct.unpack('>i', data[i + 2:i + 6])[0]
        parseAttribute(ai, data[i + 6:i + 6 + ai['02_attribute_length']], cf)
        i += 6 + ai['02_attribute_length']
        cf['16_attribute_info'].append(ai)

    if i != len(data):
        extra = binascii.hexlify(data[i:]).decode('ascii')
        raise ValueError(f'Extra bytes at end of classfile: [{extra}]')
    return cf


def dumps(cf):
    """Serialize a classfile dict back into raw .class bytes."""
    linenum_cp_index = None
    buf = io.BytesIO()
    buf.write(binascii.unhexlify(b'cafebabe'))
    buf.write(struct.pack('>h', cf['02_minor_version']))
    buf.write(struct.pack('>h', cf['03_major_version']))
    buf.write(struct.pack('>h', cf['04_constant_pool_count']))

    for cp_info in cf['05_cp_info']:
        tag = cp_info['01_tag']
        if tag == 0:
            continue
        buf.write(struct.pack('>B', tag))
        if tag == 1:  # CONSTANT_Utf8
            utf8_bytes = cp_info['03_bytes'].encode('utf-8')
            buf.write(struct.pack('>h', len(utf8_bytes)))
            buf.write(utf8_bytes)
            if cp_info['03_bytes'] == 'LineNumberTable':
                linenum_cp_index = cp_info['00_index']
        elif tag == 3:  # CONSTANT_Integer
            buf.write(struct.pack('>i', cp_info['02_bytes']))
        elif tag == 4:  # CONSTANT_Float
            buf.write(struct.pack('>f', cp_info['02_bytes']))
        elif tag in (5, 6):  # CONSTANT_Long, CONSTANT_Double
            buf.write(struct.pack('>i', cp_info['02_high_bytes']))
            buf.write(struct.pack('>i', cp_info['03_low_bytes']))
        elif tag == 7:  # CONSTANT_Class
            buf.write(struct.pack('>h', cp_info['02_name_index']))
        elif tag == 8:  # CONSTANT_String
            buf.write(struct.pack('>h', cp_info['02_string_index']))
        elif tag in (9, 10, 11):  # Fieldref, Methodref, InterfaceMethodref
            buf.write(struct.pack('>h', cp_info['02_class_index']))
            buf.write(struct.pack('>h', cp_info['03_name_and_type_index']))
        elif tag == 12:  # CONSTANT_NameAndType
            buf.write(struct.pack('>h', cp_info['02_name_index']))
            buf.write(struct.pack('>h', cp_info['03_descriptor_index']))
        elif tag == 15:  # CONSTANT_MethodHandle
            buf.write(struct.pack('>Bh', cp_info['02_reference_kind'], cp_info['03_reference_index']))
        elif tag == 16:  # CONSTANT_MethodType
            buf.write(struct.pack('>h', cp_info['02_descriptor_index']))
        elif tag in (17, 18):  # CONSTANT_Dynamic, CONSTANT_InvokeDynamic
            buf.write(struct.pack('>hh', cp_info['02_bootstrap_method_attr_index'], cp_info['03_name_and_type_index']))
        elif tag in (19, 20):  # CONSTANT_Module, CONSTANT_Package
            buf.write(struct.pack('>h', cp_info['02_name_index']))
        else:
            raise ValueError(f'Unrecognised constant pool tag: {tag}')

    buf.write(struct.pack('>h', cf['06_access_flags']))
    buf.write(struct.pack('>h', cf['07_this_class']))
    buf.write(struct.pack('>h', cf['08_super_class']))
    buf.write(struct.pack('>h', len(cf['10_interfaces'])))
    for interface in cf['10_interfaces']:
        buf.write(struct.pack('>h', interface))

    buf.write(struct.pack('>h', len(cf['12_field_info'])))
    for field in cf['12_field_info']:
        buf.write(struct.pack('>h', field['01_access_flags']))
        buf.write(struct.pack('>h', field['02_name_index']))
        buf.write(struct.pack('>h', field['03_descriptor_index']))
        buf.write(struct.pack('>h', len(field['05_attribute_info'])))
        for ai in field['05_attribute_info']:
            buf.write(writeAttribute(ai))

    buf.write(struct.pack('>h', len(cf['14_method_info'])))
    for method in cf['14_method_info']:
        buf.write(struct.pack('>h', method['01_access_flags']))
        buf.write(struct.pack('>h', method['02_name_index']))
        buf.write(struct.pack('>h', method['03_descriptor_index']))
        buf.write(struct.pack('>h', len(method['05_attribute_info'])))
        for ai in method['05_attribute_info']:
            buf.write(writeAttribute(ai, linenum_cp_index))

    buf.write(struct.pack('>h', len(cf['16_attribute_info'])))
    for ai in cf['16_attribute_info']:
        buf.write(writeAttribute(ai))

    return buf.getvalue()


# ============================================================================
# Public Library API (json-style helpers)
# ============================================================================

def loads(data):
    """Parse raw .class bytes into a classfile dict."""
    return decompile(data)


def load(filepath):
    """Read a .class file from disk and return a classfile dict."""
    with open(filepath, 'rb') as f:
        return decompile(f.read())


def dump(cf, filepath):
    """Serialize a classfile dict and write it to disk as a .class file."""
    with open(filepath, 'wb') as f:
        f.write(dumps(cf))


def compile_classfile(cf, outfile):
    """Alias for dump()."""
    dump(cf, outfile)


# ============================================================================
# CLI Entry Point
# ============================================================================

if __name__ == '__main__':
    try:
        if len(sys.argv) == 3 and sys.argv[1] == '-d':
            pprint.PrettyPrinter().pprint(load(sys.argv[2]))
        elif len(sys.argv) == 4 and sys.argv[1] == '-c':
            with open(sys.argv[2], 'r', encoding='utf-8') as infile:
                cf_obj = ast.literal_eval(infile.read())
            dump(cf_obj, sys.argv[3])
        else:
            print('usage:\n  classfile.py -d <classfile>\n  classfile.py -c <pyobjfile> <classfile>')
            sys.exit(1)
    except ValueError as err:
        sys.stderr.write(f'error: {err}\n')
        sys.exit(1)
