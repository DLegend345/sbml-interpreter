env_stack=[]
function_table={}

class SemanticError(Exception):pass

class Node:
 def evaluate(self):raise NotImplementedError
 def children(self):return []
 def __str__(self):return self.__class__.__name__

class NumberNode(Node):
 def __init__(self,x):self.x=x
 def evaluate(self):return self.x
 def __str__(self):return"Number(%s)"%self.x

class StringNode(Node):
 def __init__(self,s):self.s=s
 def evaluate(self):return self.s
 def __str__(self):return"String(%r)"%self.s

class BooleanNode(Node):
 def __init__(self,b):self.b=b
 def evaluate(self):return self.b
 def __str__(self):return"Boolean(%s)"%self.b

class ListNode(Node):
 def __init__(self,items):self.items=items
 def evaluate(self):return[e.evaluate() for e in self.items] #list
 def children(self):return list(self.items)
 def __str__(self):return"List(%d elts)"%len(self.items)

def current_env():
 if not env_stack:env_stack.append({})
 return env_stack[-1]

def lookup_variable(name):
 env=current_env()
 if name not in env:raise SemanticError("uninitialized variable %s"%name)
 return env[name]

def assign_variable(name,value):
 current_env()[name]=value

class VarNode(Node):
 def __init__(self,name):self.name=name
 def evaluate(self):return lookup_variable(self.name)
 def __str__(self):return"Var(%s)"%self.name

class IndexNode(Node):
 def __init__(self,base,idx):self.base,self.idx=base,idx
 def evaluate(self):
  b=self.base.evaluate();i=self.idx.evaluate()
  if not isinstance(i,int):raise SemanticError("non-integer index")
  if not isinstance(b,(list,str)):raise SemanticError("indexed non-list/non-string")
  if i<0 or i>=len(b):raise SemanticError("index out of bounds")
  return b[i]
 def children(self):return[self.base,self.idx]
 def __str__(self):return"Index"

class UnaryNode(Node):
 def __init__(self,op,val):self.op,self.val=op,val
 def evaluate(self):
  v=self.val.evaluate()
  if self.op=='not':
   if not isinstance(v,bool):raise SemanticError("not on non-bool")
   return not v
  raise SemanticError("unknown unary op %s"%self.op)
 def children(self):return[self.val]
 def __str__(self):return"Unary(%s)"%self.op

class BinaryNode(Node):
 def __init__(self,op,l,r):self.op,self.l,self.r=op,l,r
 def evaluate(self):
  if self.op=='andalso':
   a=self.l.evaluate()
   if not isinstance(a,bool):raise SemanticError("andalso on non-bool")
   if not a:return False
   b=self.r.evaluate()
   if not isinstance(b,bool):raise SemanticError("andalso on non-bool")
   return a and b
  if self.op=='orelse':
   a=self.l.evaluate()
   if not isinstance(a,bool):raise SemanticError("orelse on non-bool")
   if a:return True
   b=self.r.evaluate()
   if not isinstance(b,bool):raise SemanticError("orelse on non-bool")
   return a or b
  a=self.l.evaluate();b=self.r.evaluate()
  if self.op=='+':
   if isinstance(a,int)and isinstance(b,int):return a+b #add
   if isinstance(a,str)and isinstance(b,str):return a+b
   if isinstance(a,list)and isinstance(b,list):return a+b
   raise SemanticError("type error for +")
  if self.op=='-':
   if isinstance(a,int)and isinstance(b,int):return a-b
   raise SemanticError("type error for -")
  if self.op=='*':
   if isinstance(a,int)and isinstance(b,int):return a*b
   if isinstance(a,str)and isinstance(b,int):return a*b
   if isinstance(a,list)and isinstance(b,int):return a*b
   raise SemanticError("type error for *")
  if self.op=='/' or self.op=='div':
   if not(isinstance(a,int)and isinstance(b,int)):raise SemanticError("type error for div")
   if b==0:raise SemanticError("divide by zero")
   return a//b
  if self.op=='mod':
   if not(isinstance(a,int)and isinstance(b,int)):raise SemanticError("type error for mod")
   if b==0:raise SemanticError("divide by zero")
   return a%b
  if self.op=='^':
   if not(isinstance(a,int)and isinstance(b,int)):raise SemanticError("type error for ^")
   return a**b
  if self.op=='<':return a<b
  if self.op=='<=':return a<=b
  if self.op=='==':return a==b
  if self.op!='!='and self.op!='>='and self.op!='>':raise SemanticError("unknown op %s"%self.op)
  if self.op=='!=':return a!=b
  if self.op=='>=':return a>=b
  if self.op=='>':return b<a
 def children(self):return[self.l,self.r]
 def __str__(self):return"Binary(%s)"%self.op

class BlockNode(Node):
 def __init__(self,stmts):self.stmts=stmts
 def evaluate(self):
  for s in self.stmts:s.evaluate() #exec
 def children(self):return list(self.stmts)
 def __str__(self):return"Block(%d stmts)"%len(self.stmts)

class AssignNode(Node):
 def __init__(self,left,right):self.left,self.right=left,right
 def evaluate(self):
  v=self.right.evaluate()
  if isinstance(self.left,VarNode):
   assign_variable(self.left.name,v);return
  if isinstance(self.left,IndexNode):
   base=self.left.base.evaluate();idx=self.left.idx.evaluate()
   if not isinstance(base,list):raise SemanticError("cannot assign through non-list index")
   if not isinstance(idx,int):raise SemanticError("bad assignment index")
   if idx<0 or idx>=len(base):raise SemanticError("index out of bounds")
   base[idx]=v;return
  raise SemanticError("invalid assignment")
 def children(self):return[self.left,self.right]
 def __str__(self):return"Assign"

class PrintNode(Node):
 def __init__(self,expr):self.expr=expr
 def evaluate(self):print(self.expr.evaluate()) #print
 def children(self):return[self.expr]
 def __str__(self):return"Print"

class IfNode(Node):
 def __init__(self,cond,tblock,eblock=None):self.cond,self.tblock,self.eblock=cond,tblock,eblock
 def evaluate(self):
  c=self.cond.evaluate()
  if not isinstance(c,bool):raise SemanticError("non-boolean condition in if")
  if c:self.tblock.evaluate()
  elif self.eblock is not None:self.eblock.evaluate()
 def children(self):
  out=[self.cond,self.tblock]
  if self.eblock is not None:out.append(self.eblock)
  return out
 def __str__(self):return"If"

class WhileNode(Node):
 def __init__(self,cond,body):self.cond,self.body=cond,body
 def evaluate(self):
  while True:
   c=self.cond.evaluate()
   if not isinstance(c,bool):raise SemanticError("non-boolean condition in while")
   if not c:break
   self.body.evaluate()
 def children(self):return[self.cond,self.body]
 def __str__(self):return"While"

class FunctionDefNode(Node):
 def __init__(self,name,params,body,ret):self.name,self.params,self.body,self.ret=name,params,body,ret
 def evaluate(self):function_table[self.name]=self
 def children(self):return[self.body,self.ret]
 def __str__(self):return"FunctionDef(%s/%d)"%(self.name,len(self.params))

class FunctionCallNode(Node):
 def __init__(self,name,args):self.name,self.args=name,args
 def evaluate(self):
  if self.name not in function_table:raise SemanticError("undefined function %s"%self.name)
  f=function_table[self.name]
  if len(self.args)!=len(f.params):raise SemanticError("wrong number of arguments to %s"%self.name)
  vals=[a.evaluate() for a in self.args]
  frame={}
  for pname,val in zip(f.params,vals):frame[pname]=val
  env_stack.append(frame) #call
  f.body.evaluate()
  res=f.ret.evaluate()
  env_stack.pop()
  return res
 def children(self):return list(self.args)
 def __str__(self):return"Call(%s)"%self.name

class ProgramNode(Node):
 def __init__(self,fdefs,main_block,main_expr):self.fdefs,self.main_block,self.main_expr=fdefs,main_block,main_expr
 def evaluate(self):
  function_table.clear()
  for f in self.fdefs:
   if f.name in function_table:raise SemanticError("duplicate function %s"%f.name)
   function_table[f.name]=f
  env_stack.clear();env_stack.append({})
  self.main_block.evaluate()
  return self.main_expr.evaluate()
 def children(self):return list(self.fdefs)+[self.main_block,self.main_expr]
 def __str__(self):return"Program(%d functions)"%len(self.fdefs)

def print_ast(node,indent=0):
 pad="  "*indent;print(pad+str(node))
 for ch in node.children():print_ast(ch,indent+1)
